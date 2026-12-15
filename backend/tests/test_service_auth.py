"""Cloud Run calls use an ID token for the target service, not its API path."""


def test_agent4_private_service_token(monkeypatch, data_root):
    from src import validation
    from google.oauth2 import id_token

    monkeypatch.setenv("AGENT4_GOOGLE_AUTH", "true")
    audiences = []

    def token(request, audience):
        audiences.append(audience)
        return "test-id-token"

    monkeypatch.setattr(id_token, "fetch_id_token", token)
    calls = []

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"status": "succeeded"}

    def post(url, **kwargs):
        calls.append(kwargs)
        return Response()

    monkeypatch.setattr(validation.requests, "post", post)
    assert validation._post("https://runner.example/executions", {"run_id": "a"}) == {"status": "succeeded"}
    assert audiences == ["https://runner.example"]
    assert calls[0]["headers"] == {"Authorization": "Bearer test-id-token"}
