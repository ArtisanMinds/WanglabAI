from open_webui.utils.model_presentation import (
    model_group_name, model_is_hidden, sort_model_directory
)


def test_group_assignment_is_admin_owned_and_unassigned_models_use_default():
    model = {
        "id": "provider-alias",
        "tags": [{"name": "Connection"}],
        "info": {"meta": {"tags": [{"name": "  Claude  "}]}},
    }
    assert model_group_name(model) == "Claude"
    model["info"]["meta"]["tags"] = []
    assert model_group_name(model) == "Default"
    assert model_group_name({"id": "gpt-6", "provider_family": "openai"}) == "Default"


def test_image_output_uses_image_group_and_visibility_does_not_rewrite_grants():
    model = {"id": "drawing", "meta": {
        "capabilities": {"is_image_model": True},
        "tags": [{"name": "GPT"}], "hidden": True,
    }, "access_grants": [{"permission": "read"}]}
    assert model_group_name(model) == "GPT"
    model["meta"]["tags"] = []
    assert model_group_name(model) == "Image"
    assert model_is_hidden(model)
    assert model["access_grants"] == [{"permission": "read"}]


def test_group_rename_preserves_model_identity_settings_and_secondary_tags(monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from open_webui.models.models import Model, Models
    from open_webui.internal import db as database

    monkeypatch.setattr(database, "DATABASE_ENABLE_SESSION_SHARING", True)
    engine = create_engine("sqlite://")
    Model.__table__.create(engine)
    with Session(engine) as db:
        model = Model(id="gpt-display", name="GPT", user_id="owner", base_model_id="gpt-6-astra",
                      params={"temperature": 0.5}, meta={"hidden": True, "tags": [{"name": "GPT"}, {"name": "Lab"}]})
        db.add(model)
        db.commit()
        Models.rename_model_groups({"GPT": "OpenAI"}, db=db)
        db.refresh(model)
        assert model.meta == {"hidden": True, "tags": [{"name": "OpenAI"}, {"name": "Lab"}]}
        assert (model.id, model.base_model_id, model.user_id, model.params) == (
            "gpt-display", "gpt-6-astra", "owner", {"temperature": 0.5}
        )


def test_group_and_model_order_do_not_change_provider_identity():
    models = [
        {"id": "gpt-6", "catalogProvider": "responses", "tags": [{"name": "GPT"}]},
        {"id": "sonnet", "catalogProvider": "anthropic", "tags": [{"name": "Claude"}]},
        {"id": "opus", "catalogProvider": "anthropic", "tags": [{"name": "Claude"}]},
        {"id": "unassigned", "catalogProvider": "gemini"},
    ]
    ordered = sort_model_directory(
        models,
        [{"name": "Claude"}, {"name": "Default"}, {"name": "GPT"}],
        ["gpt-6", "opus", "sonnet"],
    )
    assert [model["id"] for model in ordered] == ["opus", "sonnet", "unassigned", "gpt-6"]
    assert ordered[0] is models[2]
    assert ordered[0]["catalogProvider"] == "anthropic"
