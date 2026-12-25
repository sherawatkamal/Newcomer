from guestlist import app


def test_guests_are_sorted():
    response = app.test_client().get("/guests")
    assert response.get_json() == ["Ada", "Grace", "Linus"]
