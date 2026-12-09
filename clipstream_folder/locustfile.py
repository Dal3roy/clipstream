from locust import HttpUser, task, between

class ClipstreamUser(HttpUser):
    host = "https://clipstream-czcefxdphjh3fkcv.swedencentral-01.azurewebsites.net"
    wait_time = between(1, 3)

    @task(3)
    def list_videos(self):
        self.client.get("/api/videos", name="/api/videos")

    @task(1)
    def read_one_video(self):
        self.client.get("/api/videos/v_094f8a02", name="/api/videos/{id}")