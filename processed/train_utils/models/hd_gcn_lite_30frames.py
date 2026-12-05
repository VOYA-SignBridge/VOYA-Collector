"""HD-GCN Lite with a fixed 30-frame input contract."""

from typing import Any, Dict

import torch

from .hd_gcn_lite import HandGCNLiteModel


class HandGCNLite30FramesModel(HandGCNLiteModel):
    """Keep the original layers and consume 30 already preprocessed frames."""

    seq_len = 30

    def get_model_name(self) -> str:
        return "HandGCN_Lite_30Frames"

    def get_config(self) -> Dict[str, Any]:
        return {**super().get_config(), "seq_len": self.seq_len}

    def encode(self, x_btd: torch.Tensor) -> torch.Tensor:
        if x_btd.ndim != 3 or x_btd.shape[1:] != (self.seq_len, self.input_dim):
            raise ValueError(f"Expected [batch, {self.seq_len}, {self.input_dim}], got {tuple(x_btd.shape)}")
        return super().encode(x_btd)
