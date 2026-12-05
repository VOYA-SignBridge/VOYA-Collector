"""Native TensorFlow/Keras mobile classifier for 60 × 126 hand landmarks."""

from dataclasses import dataclass
from typing import Literal

import tensorflow as tf


FRAMES, FEATURES = 60, 126
BN_MOMENTUM = 0.90
# The wrist is the root; each finger has four joints along its chain.
PARENTS = (0, 0, 1, 2, 3, 0, 5, 6, 7, 0, 9, 10, 11, 0, 13, 14, 15, 0, 17, 18, 19)
# Thumb opposition, spacing between adjacent fingertips, and finger flexion.
SHAPE_PAIRS = ((4, 8), (4, 12), (4, 16), (4, 20), (8, 12), (12, 16), (16, 20), (5, 8), (9, 12), (17, 20))


@dataclass(frozen=True)
class MobileConfig:
    width: int = 48
    palm: bool = False
    bones: bool = False
    attention: bool = False
    dropout: float = 0.15
    finger_shape: bool | Literal["xy"] = False
    phase_pool: bool = False


# Use signed palm normals and span-relative distances for the default model.
DEFAULT_MOBILE_CONFIG = MobileConfig(palm=True, finger_shape=True)


def _palm_normals(hands):
    wrist, index, pinky = hands[..., 0, :], hands[..., 5, :], hands[..., 17, :]
    u, v = index - wrist, pinky - wrist
    ux, uy, uz = tf.unstack(u, axis=-1)
    vx, vy, vz = tf.unstack(v, axis=-1)
    cross = tf.stack((uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx), axis=-1)

    def norm_sq(value):
        return tf.reduce_sum(tf.square(value), axis=-1, keepdims=True)

    uu, vv, nn = norm_sq(u), norm_sq(v), norm_sq(cross)
    valid = (norm_sq(index) > 0) & (norm_sq(pinky) > 0) & (uu > 1e-12) & (vv > 1e-12)
    valid = valid & (nn > 1e-6 * uu * vv)
    normals = cross * tf.math.rsqrt(tf.where(valid, nn, tf.ones_like(nn)))
    normals = tf.where(valid, normals, tf.zeros_like(normals))
    return tf.stack((normals[..., 0, :], -normals[..., 1, :]), axis=-2)


@tf.keras.utils.register_keras_serializable(package="VOYA")
class HandGeometry(tf.keras.layers.Layer):
    """Preserve original XYZ and append optional geometry inside the model."""

    def __init__(self, palm=False, bones=False, finger_shape=False, **kwargs):
        super().__init__(**kwargs)
        self.palm, self.bones = palm, bones
        self.finger_shape = finger_shape

    def call(self, inputs):
        hands = tf.reshape(inputs, (-1, FRAMES, 2, 21, 3))
        parts = [inputs]
        if self.palm:
            parts.append(tf.reshape(_palm_normals(hands), (-1, FRAMES, 6)))
        if self.bones:
            parent = tf.gather(hands, PARENTS, axis=-2)
            present = tf.reduce_any(tf.not_equal(hands, 0), axis=-1, keepdims=True)
            parent_present = tf.gather(present, PARENTS, axis=-2)
            # Wrist is a valid origin even when all three coordinates are zero.
            valid = present & (parent_present | tf.equal(PARENTS, 0)[..., None])
            delta = tf.where(valid, hands - parent, tf.zeros_like(hands))
            parts.append(tf.reshape(delta, (-1, FRAMES, FEATURES)))
        if self.finger_shape:
            start, end = zip(*SHAPE_PAIRS)
            landmarks = hands[..., :2] if self.finger_shape == "xy" else hands
            a, b = tf.gather(landmarks, start, axis=-2), tf.gather(landmarks, end, axis=-2)
            distance_sq = tf.reduce_sum(tf.square(a - b), axis=-1)
            if self.finger_shape == "xy":
                # hands126_v1 already scales XY by hand span. An absent hand
                # has all-zero coordinates and therefore all-zero distances.
                shape = distance_sq
            else:
                span_sq = tf.reduce_sum(tf.square(hands[..., 5, :] - hands[..., 17, :]), axis=-1, keepdims=True)
                present = tf.reduce_any(a != 0, axis=-1) & tf.reduce_any(b != 0, axis=-1)
                shape = tf.where(present, distance_sq / (distance_sq + span_sq + 1e-6), 0.0)
            parts.append(tf.reshape(shape, (-1, FRAMES, 2 * len(SHAPE_PAIRS))))
        return tf.concat(parts, axis=-1)

    def get_config(self):
        return {**super().get_config(), "palm": self.palm, "bones": self.bones,
                "finger_shape": self.finger_shape}


def build_model(num_classes: int, config: MobileConfig = DEFAULT_MOBILE_CONFIG) -> tf.keras.Model:
    """MobileNetV2-style blocks over time, with a width-one spatial axis."""
    if num_classes < 2 or config.width < 8 or not 0 <= config.dropout < 1:
        raise ValueError("Invalid class count, width, or dropout")
    layers = tf.keras.layers
    inputs = layers.Input((FRAMES, FEATURES), dtype="float32", name="frames")
    x = HandGeometry(config.palm, config.bones, config.finger_shape, name="hand_geometry")(inputs)
    x = layers.Reshape((FRAMES, 1, x.shape[-1]))(x)

    def pointwise(value, filters, *, activate, name):
        value = layers.Conv2D(filters, 1, use_bias=False, name=f"{name}_conv")(value)
        value = layers.BatchNormalization(momentum=BN_MOMENTUM, name=f"{name}_bn")(value)
        return layers.ReLU(max_value=6, name=f"{name}_relu6")(value) if activate else value

    x = pointwise(x, config.width, activate=True, name="stem")
    for i, (kernel, stride) in enumerate(((5, 1), (5, 2), (5, 1), (3, 2), (3, 1)), start=1):
        name = f"mobile_{i}"
        residual = x
        x = pointwise(x, config.width * 2, activate=True, name=f"{name}_expand")
        # TensorFlow's native GPU depthwise kernel requires equal row/column
        # strides. The singleton width stays 1 under SAME padding either way.
        x = layers.DepthwiseConv2D((kernel, 1), strides=(stride, stride), padding="same",
                                  use_bias=False, name=f"{name}_depthwise")(x)
        x = layers.BatchNormalization(momentum=BN_MOMENTUM, name=f"{name}_depthwise_bn")(x)
        x = layers.ReLU(max_value=6, name=f"{name}_depthwise_relu6")(x)
        x = pointwise(x, config.width, activate=False, name=f"{name}_linear")
        if stride == 1:
            x = layers.Add(name=f"{name}_skip")([x, residual])

    x = layers.Reshape((FRAMES // 4, config.width))(x)
    peak = layers.GlobalMaxPooling1D(name="temporal_max")(x)
    if config.phase_pool:
        # Retain the order of the beginning, middle, and end of the gesture.
        mean = layers.Flatten()(layers.AveragePooling1D((FRAMES // 4) // 3, name="temporal_phase_average")(x))
    elif config.attention:
        weights = layers.Softmax(axis=1)(layers.Dense(1, name="temporal_attention")(x))
        # Dot produces a weighted sum, since the weights sum to 1 over time.
        mean = layers.Flatten()(layers.Dot(axes=1)([weights, x]))
    else:
        mean = layers.GlobalAveragePooling1D(name="temporal_average")(x)
    x = layers.Concatenate()([mean, peak])
    x = layers.Dropout(config.dropout)(x)
    logits = layers.Dense(num_classes, name="logits")(x)
    return tf.keras.Model(inputs, logits, name="voya_mobile_hand_tf")
