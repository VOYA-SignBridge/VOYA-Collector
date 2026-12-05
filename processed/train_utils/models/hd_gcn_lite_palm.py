"""HD-GCN Lite with a signed palm-normal branch over the original 60 frames."""

from typing import Any, Dict

import torch
import torch.nn as nn

from .hd_gcn_lite import HandGCNLiteModel


WRIST, INDEX_MCP, PINKY_MCP = 0, 5, 17


def palm_normals(x_btd: torch.Tensor) -> torch.Tensor:
    """Return [B, T, 2, 3] unit normals in the input coordinate system.

    Input order is left then right, 21 XYZ landmarks each. Opposite signs
    for the two slots make the normals transform like directions when the
    training augmentation reflects X and swaps hands. With hands126_v1,
    these are orientation cues: XY and Z are not in the same physical units.
    """
    batch, frames, _ = x_btd.shape
    hands = x_btd.reshape(batch, frames, 2, 21, 3)
    wrist = hands[..., WRIST, :]
    index = hands[..., INDEX_MCP, :]
    pinky = hands[..., PINKY_MCP, :]
    u, v = index - wrist, pinky - wrist

    # Express the cross product with primitive operations for export.
    ux, uy, uz = u.unbind(dim=-1)
    vx, vy, vz = v.unbind(dim=-1)
    cross = torch.stack((uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx), dim=-1)
    norm_sq = cross.square().sum(dim=-1, keepdim=True)
    u_sq = u.square().sum(dim=-1, keepdim=True)
    v_sq = v.square().sum(dim=-1, keepdim=True)

    # A zero MCP is missing/dropped. The wrist may validly be zero after
    # centering. Reject tiny rays and almost-collinear rays (sin² of angle).
    has_mcps = (index.square().sum(dim=-1, keepdim=True) > 0) & (
        pinky.square().sum(dim=-1, keepdim=True) > 0
    )
    valid = has_mcps & (u_sq > 1e-12) & (v_sq > 1e-12) & (norm_sq > 1e-6 * u_sq * v_sq)
    denom_sq = torch.where(valid, norm_sq, torch.ones_like(norm_sq))
    normals = torch.where(valid, cross * torch.rsqrt(denom_sq), torch.zeros_like(cross))
    return torch.stack((normals[..., 0, :], -normals[..., 1, :]), dim=-2)


class HandGCNLitePalmModel(HandGCNLiteModel):
    """Fuse six palm direction values with the spatial GCN features per frame."""

    seq_len = 60

    def __init__(self, input_dim: int, output_dim: int, **kwargs: Any):
        if input_dim != 126:
            raise ValueError("HandGCNLitePalmModel requires 126 XYZ hand coordinates per frame")
        super().__init__(input_dim, output_dim, **kwargs)
        self._model_name = "HandGCN_Lite_Palm"
        self.palm_projection = nn.Linear(6, self.gcn_channels, bias=False)
        # Start with the same forward path as the baseline. The extra branch
        # learns how much to use the directions through the usual class loss.
        nn.init.zeros_(self.palm_projection.weight)

    def encode(self, x_btd: torch.Tensor) -> torch.Tensor:
        if x_btd.ndim != 3 or x_btd.shape[1:] != (self.seq_len, self.input_dim):
            raise ValueError(f"Expected [batch, {self.seq_len}, {self.input_dim}], got {tuple(x_btd.shape)}")
        direction = self.palm_projection(palm_normals(x_btd).flatten(start_dim=-2))
        return self._encode_temporal(self._encode_spatial(x_btd) + direction)

    def get_config(self) -> Dict[str, Any]:
        return {
            **super().get_config(),
            "seq_len": self.seq_len,
            "palm_orientation": {
                "computed_inside_model": True,
                "landmarks": [WRIST, INDEX_MCP, PINKY_MCP],
                "hand_slot_signs": [1, -1],
                "fusion": "per_frame_residual_before_temporal_conv",
            },
        }
