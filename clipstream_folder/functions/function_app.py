"""Video processing for Clipstream.

Runs when a file lands in the raw-uploads container, named like v_1234/original.mp4.
It converts the video to 720p MP4, transcribes the audio with Azure AI Speech, saves the
converted file to converted-videos, then updates the video's document in Cosmos DB so it
shows as "ready" with its transcript.
"""
import json
import logging
import os
import subprocess
import tempfile
from pathlib import Path

import azure.functions as func
import imageio_ffmpeg
import requests
from azure.cosmos import CosmosClient
from azure.storage.blob import BlobServiceClient, ContentSettings

app = func.FunctionApp()

RAW_CONTAINER = "raw-uploads"
CONVERTED_CONTAINER = "converted-videos"
# Fast transcription: a single synchronous request, good for short clips.
SPEECH_URL = "https://{region}.api.cognitive.microsoft.com/speechtotext/transcriptions:transcribe?api-version=2024-11-15"


def _ffmpeg(*args: str) -> None:
    # imageio-ffmpeg ships its own FFmpeg binary, so nothing needs installing on Azure.
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", *args], check=True, capture_output=True)


def _videos_container():
    client = CosmosClient(os.environ["COSMOS_URI"], credential=os.environ["COSMOS_KEY"])
    database = client.get_database_client(os.environ.get("COSMOS_DATABASE", "SharedDB"))
    return database.get_container_client("videos")


def _blob_service() -> BlobServiceClient:
    account = os.environ["AZURE_STORAGE_ACCOUNT"]
    return BlobServiceClient(
        account_url=f"https://{account}.blob.core.windows.net",
        credential=os.environ["AZURE_STORAGE_KEY"],
    )


def _transcribe(wav_path: Path) -> list[str]:
    definition = json.dumps({"locales": ["en-GB"]})
    with wav_path.open("rb") as audio:
        response = requests.post(
            SPEECH_URL.format(region=os.environ["SPEECH_REGION"]),
            headers={"Ocp-Apim-Subscription-Key": os.environ["SPEECH_KEY"]},
            files={
                "audio": ("audio.wav", audio, "audio/wav"),
                "definition": (None, definition, "application/json"),
            },
            timeout=300,
        )
    response.raise_for_status()
    body = response.json()
    phrases = [p["text"] for p in body.get("phrases", []) if p.get("text")]
    if phrases:
        return phrases
    combined = body.get("combinedPhrases", [])
    return [combined[0]["text"]] if combined else []


# The blob path is "raw-uploads/v_1234/original.mp4". Trigger on any file in the container.
# source="EventGrid" means Azure pushes a notification when a file arrives, instead of the
# function polling the storage account. This works reliably on the Flex Consumption plan.
@app.blob_trigger(
    arg_name="blob",
    path=RAW_CONTAINER + "/{name}",
    connection="RAW_STORAGE_CONNECTION",
    source="EventGrid",
)
def process_upload(blob: func.InputStream):
    logging.info("Blob name received: %s", blob.name)
    if not blob.name.startswith(RAW_CONTAINER + "/"):
        logging.info("Ignoring non-raw blob %s", blob.name)
        return

    name = blob.name
    if name.startswith(RAW_CONTAINER + "/"):
        name = name[len(RAW_CONTAINER) + 1:]
    video_id = name.split("/")[0]
    suffix = Path(name).suffix or ".mp4"
    logging.info("Processing video %s from %s", video_id, name)

    videos = _videos_container()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp, "original" + suffix)
            source.write_bytes(blob.read())

            converted = Path(tmp, "720p.mp4")
            _ffmpeg(
                "-i", str(source),
                "-vf", "scale=-2:720",
                "-c:v", "libx264", "-preset", "veryfast",
                "-c:a", "aac",
                "-movflags", "+faststart",
                str(converted),
            )

            wav = Path(tmp, "audio.wav")
            _ffmpeg("-i", str(converted), "-vn", "-ac", "1", "-ar", "16000", str(wav))

            target = f"{video_id}/720p.mp4"
            _blob_service().get_blob_client(CONVERTED_CONTAINER, target).upload_blob(
                converted.read_bytes(),
                overwrite=True,
                content_settings=ContentSettings(content_type="video/mp4"),
            )

            transcript = _transcribe(wav)

        videos.patch_item(
            item=video_id,
            partition_key=video_id,
            patch_operations=[
                {"op": "set", "path": "/status", "value": "ready"},
                {"op": "set", "path": "/renditions", "value": [f"{CONVERTED_CONTAINER}/{target}"]},
                {"op": "set", "path": "/transcript", "value": transcript},
            ],
        )
        logging.info("Video %s is ready with %d transcript lines", video_id, len(transcript))
    except Exception:
        logging.exception("Processing failed for %s", video_id)
        try:
            videos.patch_item(
                item=video_id,
                partition_key=video_id,
                patch_operations=[{"op": "set", "path": "/status", "value": "failed"}],
            )
        except Exception:
            logging.exception("Could not mark %s as failed", video_id)
        raise
