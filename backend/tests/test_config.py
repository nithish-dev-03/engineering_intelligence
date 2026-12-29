from app.core.config import Settings

def test_model_configuration_is_independent():
    settings = Settings(chat_model="chat", embedding_model="embed", pdf_read_model="pdf", cad_vision_model="cad")
    assert (settings.chat_model, settings.embedding_model, settings.pdf_read_model, settings.cad_vision_model) == ("chat", "embed", "pdf", "cad")

