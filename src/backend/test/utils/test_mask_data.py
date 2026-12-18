from bisheng.utils.mask_data import JsonFieldMasker


def test_mask_json_masks_sensitive_fields_inside_lists():
    masker = JsonFieldMasker()
    original = {
        "providers": [
            {"name": "a", "api_key": "sk-secret-a"},
            {"name": "b", "config": {"password": "hunter2"}},
        ],
        "api_key": "sk-top",
    }

    masked = masker.mask_json(original)

    assert masked == {
        "providers": [
            {"name": "a", "api_key": "********"},
            {"name": "b", "config": {"password": "********"}},
        ],
        "api_key": "********",
    }
    # The stored values survive a save of the masked payload.
    assert masker.update_json_with_masked(original, masked) == original


def test_update_json_with_masked_accepts_replacement_inside_list():
    masker = JsonFieldMasker()
    original = {"providers": [{"name": "a", "api_key": "sk-secret-a"}]}
    masked = masker.mask_json(original)
    masked["providers"][0]["api_key"] = "sk-replacement"

    updated = masker.update_json_with_masked(original, masked)

    assert updated["providers"][0]["api_key"] == "sk-replacement"


def test_mask_json_masks_list_valued_sensitive_field():
    masker = JsonFieldMasker()
    original = {"api_key": ["sk-one", "sk-two"]}

    masked = masker.mask_json(original)

    assert masked == {"api_key": ["********", "********"]}
    assert masker.update_json_with_masked(original, masked) == original
