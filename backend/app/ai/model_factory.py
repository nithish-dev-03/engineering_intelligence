from ..core.config import get_settings
class ModelConfigurationError(RuntimeError): pass
def configured_chat_model(purpose: str = "chat"):
    settings = get_settings()
    if not settings.google_api_key or not settings.chat_model: raise ModelConfigurationError("GOOGLE_API_KEY and CHAT_MODEL must be configured for conversational AI")
    from langchain_google_genai import ChatGoogleGenerativeAI
    model_name = settings.structural_extraction_model if purpose == "structural_extraction" and settings.structural_extraction_model else settings.chat_model
    return ChatGoogleGenerativeAI(model=model_name, google_api_key=settings.google_api_key, temperature=settings.ai_temperature, max_retries=settings.ai_max_retries, timeout=settings.ai_timeout)
def configured_embedding_model():
    settings = get_settings()
    if not settings.google_api_key or not settings.embedding_model: raise ModelConfigurationError("GOOGLE_API_KEY and EMBEDDING_MODEL must be configured for embeddings")
    from langchain_google_genai import GoogleGenerativeAIEmbeddings
    return GoogleGenerativeAIEmbeddings(model=settings.embedding_model, google_api_key=settings.google_api_key, dimensions=settings.embedding_dimensions)

