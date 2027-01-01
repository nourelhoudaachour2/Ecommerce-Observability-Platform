from tagging import CategoryClassifier, extract_entities, extra_tags, tag_logs

EXAMPLES = [
    ("Payment accepted", "payment-service", 300), ("Payment declined by the bank", "payment-service", 20),
    ("Stock level checked", "inventory-service", 300), ("Insufficient stock", "inventory-service", 20),
    ("Invalid credentials", "auth-service", 80), ("User logged in", "auth-service", 900),
]


def test_entities_are_extracted_once():
    message = ("Login failed for user=sami from 10.0.0.7 and 10.0.0.7, "
               "mail sami@example.com, see https://shop.example.com/help.")
    assert extract_entities(message) == {
        "ip": ["10.0.0.7"], "email": ["sami@example.com"],
        "url": ["https://shop.example.com/help"], "username": ["sami"],
    }


def test_ordinary_text_has_no_entity():
    assert extract_entities("User logged in, version 1.2.3.4.5 and 999.1.1.1") == {}
    assert extract_entities(None) == {}


def test_extra_tags():
    log = {"level": "ERROR", "status_code": 504, "response_time_ms": 4000, "message": "Gateway"}
    assert extra_tags(log) == ["error", "slow", "timeout"]
    assert extra_tags({"message": "Invalid credentials"}) == ["security"]


def test_service_gives_the_category_and_text_is_classified_without_it():
    model = CategoryClassifier().fit(EXAMPLES)
    known, unknown, strange = tag_logs([
        {"service": "payment-service", "message": "anything"},
        {"service": "uploaded-file", "message": "Payment refused by the bank"},
        {"service": "uploaded-file", "message": "zzz"},
    ], model)
    assert (known["category"], known["category_confidence"]) == ("payment", 1.0)
    assert unknown["category"] == "payment" and unknown["category_confidence"] < 1
    assert strange["category"] == "other"


def test_without_examples_everything_is_other():
    assert CategoryClassifier().fit([]).predict(["Payment accepted"]) == [("other", 0.0)]
