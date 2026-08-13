from src.geo import format_distance, haversine_distance_m


def test_haversine_distance_is_reasonable_for_one_degree_latitude() -> None:
    distance = haversine_distance_m(0.0, 0.0, 1.0, 0.0)
    assert 110_000 < distance < 112_500


def test_format_distance() -> None:
    assert format_distance(350) == "約350m"
    assert format_distance(1500) == "約1.5km"

