from locust import HttpUser, task, constant
from threading import Lock

request_count = 0
lock = Lock()
TARGET = 10000

class PushpaUser(HttpUser):
    wait_time = constant(0)

    @task
    def get_temples(self):
        global request_count

        self.client.get("/api/temples/")

        with lock:
            request_count += 1
            if request_count >= TARGET:
                self.environment.runner.quit()
