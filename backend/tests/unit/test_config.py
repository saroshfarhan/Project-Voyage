"""Ensure config loads correctly and enforces expected defaults."""
from app.core.config import get_settings


def test_settings_load():
    s = get_settings()
    assert s.app_name == "Project Voyage API"
    assert s.app_version == "0.1.0"


def test_kafka_topics_are_set():
    s = get_settings()
    assert s.kafka_topic_vessel_positions == "vessel_positions"
    assert s.kafka_topic_flight_positions == "flight_positions"
    assert s.kafka_topic_weather_events == "weather_events"
    assert s.kafka_topic_osint_events == "osint_events"


def test_cors_origins_is_list():
    s = get_settings()
    assert isinstance(s.cors_origins, list)
    assert len(s.cors_origins) > 0
