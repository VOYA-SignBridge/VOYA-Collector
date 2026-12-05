"""
Sign Language Model Architectures

Supported models:
- TCN: Temporal Convolutional Network
- CNN: Convolutional Neural Network
- LSTM: Long Short-Term Memory
- BiGRU_Attention: Bidirectional GRU with Attention
- HandGCN: Hand Skeleton Graph Convolutional Network
- HandGCN_Lite: HD-GCN with direct in-memory TFLite export support
- HandGCN_Lite_30Frames: fixed 30-frame variant for the CLI TFLite path
- HandGCN_Lite_Palm: 60-frame variant with an internal palm direction branch
- TensorFlow Finger-shape: models.tensorflow_hand_model, selected through train_tcn
"""

from importlib import import_module


# Importing the TensorFlow architecture must also work in a TensorFlow-only venv.
_CLASS_MODULES = {
    "SignLanguageModel": "base",
    "TCNModel": "tcn",
    "CNNModel": "cnn",
    "LSTMModel": "lstm",
    "BiGRUAttentionModel": "bigru_attention",
    "HandGCNModel": "hd_gcn",
    "HandGCNLiteModel": "hd_gcn_lite",
    "HandGCNLite30FramesModel": "hd_gcn_lite_30frames",
    "HandGCNLitePalmModel": "hd_gcn_lite_palm",
}

__all__ = [
    "SignLanguageModel",
    "TCNModel",
    "CNNModel",
    "LSTMModel",
    "BiGRUAttentionModel",
    "HandGCNModel",
    "HandGCNLiteModel",
    "HandGCNLite30FramesModel",
    "HandGCNLitePalmModel",
]

_REGISTRY_CLASSES = {
    "tcn": "TCNModel",
    "cnn": "CNNModel",
    "lstm": "LSTMModel",
    "bigru_attention": "BiGRUAttentionModel",
    "handgcn": "HandGCNModel",
    "hdgcn": "HandGCNModel",  # Backward compatibility alias
    "hd_gcn": "HandGCNModel",
    "hdgcn_lite": "HandGCNLiteModel",
    "hdgcn_lite_30frames": "HandGCNLite30FramesModel",
    "hdgcn_lite_palm": "HandGCNLitePalmModel",
}


def __getattr__(name):
    if name in globals():
        return globals()[name]
    if name == "MODEL_REGISTRY":
        value = {key: __getattr__(class_name) for key, class_name in _REGISTRY_CLASSES.items()}
    elif name in _CLASS_MODULES:
        value = getattr(import_module(f".{_CLASS_MODULES[name]}", __name__), name)
    else:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    globals()[name] = value
    return value


def get_model(model_name: str, *args, **kwargs):
    """Factory function để lấy model từ registry"""
    return get_model_class(model_name)(*args, **kwargs)


def get_model_class(model_name: str):
    """Lấy model class (chưa instantiate)"""
    registry = __getattr__("MODEL_REGISTRY")
    if model_name.lower() not in registry:
        available = list(registry.keys())
        raise ValueError(
            f"Unknown model: {model_name}. Available: {available}"
        )
    return registry[model_name.lower()]
