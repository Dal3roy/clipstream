import json
import logging
import os
import urllib.request

"""Sentiment analysis for comments.

Step 3 uses a word list so the API works offline. Step 5 replaces the body of
analyse() with a call to Azure AI Language. The return shape must stay the same,
because the frontend reads label and scores directly.
"""
import re

POSITIVE = {
    "love", "great", "amazing", "good", "clean", "worked", "best", "favourite", "nice",
    "perfect", "thanks", "awesome", "brilliant", "saving", "satisfying",
}
NEGATIVE = {
    "bad", "hate", "worst", "boring", "awful", "terrible", "wrong", "fail", "broken",
    "annoying", "disappointed", "blurry",
}

def _azure_sentiment(text):
    endpoint = os.environ["LANGUAGE_ENDPOINT"].rstrip("/")
    body = json.dumps({
        "kind": "SentimentAnalysis",
        "parameters": {"modelVersion": "latest"},
        "analysisInput": {"documents": [{"id": "1", "language": "en", "text": text}]},
    }).encode()
    request = urllib.request.Request(
        f"{endpoint}/language/:analyze-text?api-version=2023-04-01",
        data=body,
        headers={"Ocp-Apim-Subscription-Key": os.environ["LANGUAGE_KEY"],
                 "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        document = json.load(response)["results"]["documents"][0]
    scores = document["confidenceScores"]
    label = document["sentiment"]
    if label == "mixed":
        label = max(scores, key=scores.get)
    return {"label": label, "scores": scores}


def analyse(text):
    if os.environ.get("LANGUAGE_ENDPOINT") and os.environ.get("LANGUAGE_KEY"):
        try:
            return _azure_sentiment(text)
        except Exception:
            logging.exception("Azure sentiment failed, using word list")
    return _word_list_analyse(text)


def _word_list_analyse(text: str) -> dict:
    words = re.findall(r"[a-z']+", text.lower())
    pos = sum(word in POSITIVE for word in words)
    neg = sum(word in NEGATIVE for word in words)

    if pos > neg:
        label = "positive"
    elif neg > pos:
        label = "negative"
    else:
        label = "neutral"

    total = pos + neg + 2
    return {
        "label": label,
        "scores": {
            "positive": round((pos + 1) / total, 2),
            "neutral": round(1 / total, 2),
            "negative": round((neg + 1) / total, 2),
        },
    }
