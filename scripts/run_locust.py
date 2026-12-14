"""Locust load test scenarios for high-concurrency multi-tenant traffic."""
import random
from locust import HttpUser, between, task


class NomadApiUser(HttpUser):
    """Simulates multi-tenant client making high-concurrency API calls."""
    wait_time = between(0.05, 0.5)

    def on_start(self):
        """Register a unique tenant and obtain an API key for the user session."""
        rand_id = random.randint(1000, 999999)
        reg_payload = {
            "tenant_name": f"Stress Tenant {rand_id}",
            "email": f"loaduser_{rand_id}@loadtest.com",
            "password": "LoadTestSecret123!",
        }
        res = self.client.post("/auth/register", json=reg_payload)
        if res.status_code == 201:
            token = res.json()["access_token"]
            # Provision an API Key
            key_res = self.client.post(
                "/keys",
                headers={"Authorization": f"Bearer {token}"},
                json={"name": "Locust Key", "scope": "write"},
            )
            if key_res.status_code == 201:
                self.api_key = key_res.json()["raw_key"]
            else:
                self.api_key = None
        else:
            self.api_key = None

    @task(5)
    def check_health(self):
        """Regular healthcheck probe."""
        self.client.get("/health")

    @task(10)
    def list_projects(self):
        """Read projects list using M2M API Key."""
        if not self.api_key:
            return
        headers = {"X-API-Key": self.api_key}
        with self.client.get("/projects", headers=headers, catch_response=True) as response:
            if response.status_code == 429:
                response.success()  # Rate limit triggered as expected under stress
            elif response.status_code in [200, 201]:
                response.success()

    @task(3)
    def create_project(self):
        """Write new project using M2M API Key."""
        if not self.api_key:
            return
        headers = {"X-API-Key": self.api_key}
        payload = {"name": f"Load Project {random.randint(1, 10000)}"}
        with self.client.post("/projects", headers=headers, json=payload, catch_response=True) as response:
            if response.status_code == 429:
                response.success()  # Rate limit exceeded gracefully handled
            elif response.status_code == 201:
                response.success()

    @task(2)
    def view_reports(self):
        """Fetch usage report."""
        if not self.api_key:
            return
        headers = {"X-API-Key": self.api_key}
        with self.client.get("/reports/usage", headers=headers, catch_response=True) as response:
            if response.status_code == 429:
                response.success()
            elif response.status_code == 200:
                response.success()
