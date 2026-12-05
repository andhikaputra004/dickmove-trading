def test_drawings_are_saved_per_symbol(client):
    drawing = {"id": "a", "name": "segment", "lock": False, "visible": True,
               "points": [{"timestamp": 1704189600000, "value": 2060.5}, {"timestamp": 1704193200000, "value": 2071.25}],
               "styles": {"line": {"color": "#ff0000", "size": 2}}, "extendData": None}
    assert client.put("/api/drawings/XAUUSD", json=[drawing]).status_code == 200
    assert client.get("/api/drawings/XAUUSD").json() == [drawing]
    assert client.get("/api/drawings/GBPUSD").json() == []
    client.put("/api/drawings/XAUUSD", json=[])
    assert client.get("/api/drawings/XAUUSD").json() == []


def test_drawing_without_name_or_points_is_rejected(client):
    assert client.put("/api/drawings/XAUUSD", json=[{"id": "a"}]).status_code == 422
