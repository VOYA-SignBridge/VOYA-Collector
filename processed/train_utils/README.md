# Training utilities

This folder contains helpers to load the dataset and a ready-to-run TCN trainer.

## Files
- `dataset_loader.py`: Loads `.npz` feature sequences with metadata and provides a padding collate.
- `run_loader_sanity.py`: Prints a few samples from `processed/splits/train.csv` to verify shapes.
- `train_tcn.py`: Trains a Temporal Convolutional Network (TCN) classifier on the splits.
- `models/hd_gcn_lite.py`: HD-GCN variant with direct `nn.Linear` graph projections; keeps the original graph, pooling, temporal convolutions and attention.
- `export_tflite.py`: Exports an in-memory trained model directly using `litert_torch.convert(model.eval(), sample_inputs)` and `edge_model.export(...)`.

## HD-GCN Lite: direct TFLite output

Once a compatible Linux LiteRT Torch environment has been prepared separately:

```bash
python -m processed.train_utils.train_tcn --model_type hdgcn_lite --epochs 80 --batch_size 32
```

The existing trainer prerequisites still apply, including valid splits and the
pinned vocabulary registry snapshot (`VOCABULARY_REGISTRY_PATH` when needed).

Uses the same split/data arguments and graph hyperparameters as `hdgcn`.
Training restores the best validation state **in memory**, then exports float32
`handgcn_lite_*.tflite` directly. No intermediate `.pt` is written. Outputs also
include `.metadata.json` (class mapping, preprocessing/training contract, model
configuration and conversion parity checks) and the usual training `.json` summary.
The graph returns logits; preprocessing remains external and must match training.
Export shape is fixed to `[1, 60, input_dim]`, normally `[1, 60, 126]`.

To export a model from your own training code:

```python
from processed.train_utils.models import HandGCNLiteModel
from processed.train_utils.export_tflite import export_tflite

model = HandGCNLiteModel.from_config(126, num_classes, model_config)
# Train model here and restore your best in-memory state_dict, if applicable.
export_tflite(model, "handgcn_lite.tflite", sample_input=preprocessed_clip)
```

`preprocessed_clip` must be a float tensor of shape `[1, 60, 126]`. Constructing
the model alone does not train it. The exporter copies the model to CPU/eval,
checks PyTorch/TFLite output parity before writing, and leaves the caller's model
unchanged. Architecture construction/training imports no LiteRT dependency.
There is no claim of a smaller model or better accuracy than original HD-GCN.

This is currently a **CLI training/export path**. The web training job tracker,
promotion and realtime loader still consume PyTorch checkpoints; deploying a
TFLite artifact there requires separate runtime integration. The TFLite final
record uses `artifact_path` and leaves `checkpoint_path` empty intentionally.

Official conversion/environment documentation:
https://github.com/google-ai-edge/litert-torch
and https://github.com/google-ai-edge/litert-torch/blob/main/docs/pytorch_converter/README.md

Checks that need only the existing PyTorch environment:

```bash
python -m unittest processed.train_utils.test_hd_gcn_lite -v
```

The real conversion/reload test is skipped if `litert_torch` is absent. Exporter
test doubles verify control flow only and do not prove TFLite compatibility.

## HD-GCN Lite 30 frame

Trong WSL, kích hoạt môi trường LiteRT rồi chạy từ thư mục gốc repo. Ví dụ
với bộ chia Bảng chữ cái đã chuẩn bị:

```bash
split_dir=processed/splits/operational/newdata-20261019-bang-chu-cai
python -m processed.train_utils.train_tcn \
  --model_type hdgcn_lite_30frames \
  --train_csv "$split_dir/train.csv" --val_csv "$split_dir/val.csv" \
  --test_csv "$split_dir/test.csv" --features_root dataset/features \
  --dialect bang-chu-cai --epochs 2 --device cuda \
  --out_dir processed/train_utils/outputs/wsl-bang-chu-cai-30frames-smoke
```

Đổi `--epochs 2` thành `--epochs 80` sau khi lượt chạy thử xuất thành công.
Với Hòa đê, đổi hậu tố của `split_dir` và `--dialect` thành `hoa-de`, rồi
chọn thư mục kết quả riêng.

Loader đọc `.npz` 60 frame như cũ, sau đó lấy 30 frame rải đều từ đầu đến
cuối clip cho cả train, validation và test. Bản Lite cũ vẫn dùng 60 frame.
Model mới xuất `.tflite` trực tiếp với input float32 `[1, 30, 126]`. Metadata
ghi chỉ số frame gốc tại `training_contract.preprocess_contract.temporal_sampling`;
ứng dụng dùng đúng các chỉ số đó và giữ cùng cách tiền xử lý tọa độ.
Việc rút mẫu trên toàn clip không tự rút ngắn thời gian thu camera.

## HD-GCN Lite 60 frame với hướng lòng bàn tay

Dùng `--model_type hdgcn_lite_palm` thay cho `hdgcn_lite` trong lệnh train
60 frame, và đặt `--out_dir` riêng. Ví dụ chạy thử Bảng chữ cái trên WSL:

```bash
split_dir=processed/splits/operational/newdata-20261019-bang-chu-cai
VOYA_FEATURE_VERSION=v1 python -m processed.train_utils.train_tcn \
  --model_type hdgcn_lite_palm \
  --train_csv "$split_dir/train.csv" --val_csv "$split_dir/val.csv" \
  --test_csv "$split_dir/test.csv" --features_root dataset/features \
  --dialect bang-chu-cai --epochs 2 --device cuda \
  --out_dir processed/train_utils/outputs/wsl-bang-chu-cai-palm-smoke
```

Model giữ đầu vào TFLite float32 `[1, 60, 126]`. Trong mỗi frame, model tự
tính hai vector pháp tuyến có dấu từ cổ tay (0), gốc ngón trỏ (5) và gốc
ngón út (17). Sáu giá trị được chiếu qua một lớp tuyến tính và cộng vào
đặc trưng GCN trước tích chập thời gian. Không cần sửa `.npz` hay tính sáu
giá trị đó ở phía ứng dụng. Tiền xử lý tọa độ và thứ tự hai tay vẫn phải
khớp với lúc train.

Với `v1`, XY và Z có thang khác nhau, nên vector là tín hiệu gần đúng của
hướng lòng bàn tay. Dùng cùng bộ chia, feature version và cấu hình train
khi so sánh với bản gốc; ưu tiên xem các lớp dễ nhầm do hướng bàn tay.

## Model mobile TensorFlow/Keras

`models/tensorflow_hand_model.py` nhận landmarks `[batch, 60, 126]` và dùng các
khối MobileNetV2 theo thời gian. Cấu hình mặc định thêm pháp tuyến lòng bàn tay
có dấu và khoảng cách giữa các mốc ngón tay theo tỷ lệ với bề rộng lòng bàn tay.
Model giữ tiền xử lý `hands126_v1`; dữ liệu đầu vào vẫn là `sequence` từ NPZ.

Trong WSL, từ thư mục gốc repo, dùng môi trường riêng:

```bash
python3 -m venv ~/.venvs/voya-tensorflow
source ~/.venvs/voya-tensorflow/bin/activate
python -m pip install 'tensorflow[and-cuda]==2.20.0'

python -m processed.train_utils.train_tcn \
  --model_type tensorflow_hand_model \
  --split-dir processed/splits/operational/newdata-20261019-bang-chu-cai \
  --epochs 45
```

Chọn `--model_type tensorflow_hand_model` để train cấu hình mặc định một lượt
trên split vận hành có `split_metadata.json`. Thêm `--study --epochs 30` để
chạy lại sáu cấu hình ban đầu, hoặc `--config-from /đường/dẫn/study.json` để
train một cấu hình từ báo cáo cũ hoặc từ `training_study.json` của chế độ
`--train-only`. Test chỉ dùng sau khi đã chọn cấu hình. Split hiện
tại chia theo mẫu, không tách người ký. Dùng `--device cpu` để chạy trên CPU.
Có thể đổi `--split-dir` sang bộ khác, ví dụ `newdata-20261019-hoa-de`.

Output mặc định nằm trong `processed/train_utils/outputs/tf-mobile-<split>-<ngày_giờ>`.
Sau khi train và xuất thành công, thư mục có đúng hai file. `model_float16.tflite`
là model tốt nhất theo validation, xuất bằng `tf.lite.TFLiteConverter` với toán tử
TFLite tích hợp. `index_to_label.json` ánh xạ chỉ số đầu ra sang nhãn.
Model nhận float32 `[1, 60, 126]` và trả về logits float32 `[1, số_nhãn]`.
Kết quả các lượt được in trên terminal.

Để kiểm tra đầu ra TFLite và đo latency CPU WSL, cài thêm
`python -m pip install 'ai-edge-litert==2.2.0'` rồi thêm `--verify-tflite` vào
lệnh train. `--train-only` giữ `model.keras` và `training_study.json` để xuất
sau. Dùng `--export-from <thư_mục_output>` với cùng `--split-dir` để xuất từ
hai file đó. Gói kiểm thử cũng dùng
LiteRT để mở file, chạy bằng
`python -m unittest processed.train_utils.test_tensorflow_hand_model -v`.

## Prerequisites
- Python 3.10+ (khuyến nghị) để cài dependency ổn định nhất.
- Nếu bạn chỉ train từ feature `.npz` đã có sẵn thì Python 3.8 vẫn chạy được code, nhưng nhiều wheel (numpy/matplotlib/mediapipe) có thể không còn hỗ trợ đầy đủ.
- `numpy`
- `torch` (CPU or CUDA build that matches your environment)

## Cài đặt an toàn (khuyến nghị)

Nguyên tắc:
- Không cài global vào Windows.
- Tạo 1 virtualenv riêng cho training.
- Dùng requirements đã pin version để tránh “vỡ” môi trường.

Tạo venv (chạy từ repo root):

```powershell
py -3.10 -m venv .venv-train
.\.venv-train\Scripts\activate
python -m pip install --upgrade pip
```

Cài dependency train:

```powershell
pip install -r processed/requirements-train.txt
```

Nếu cần cài riêng PyTorch CPU:

- CPU (an toàn/dễ nhất):

```powershell
pip install torch --index-url https://download.pytorch.org/whl/cpu
```

- CUDA: lấy đúng lệnh theo máy bạn tại https://pytorch.org/get-started/locally/

Kiểm tra môi trường:

```powershell
python -c "import numpy, torch; print('numpy', numpy.__version__); print('torch', torch.__version__)"
pip check
```

Gỡ venv khỏi session:

```powershell
deactivate
```

```powershell
pip install numpy
pip install torch --index-url https://download.pytorch.org/whl/cpu
```

If you have CUDA, refer to https://pytorch.org/get-started/locally/ for the correct command.

## Dataset expectations
- App dữ liệu nằm ở `<repo>/dataset/`:
	- `dataset/labels.csv`
	- `dataset/samples/samples.csv`
	- `dataset/features/.../*.npz` (mỗi sample 1 file, key chính là `sequence`)
- Splits sẽ được sinh ra ở `processed/splits/{train,val,test}.csv`.
- Optional label maps ở `processed/analysis/{label_to_index.json,index_to_label.json}`.

## Quick checks
Tạo splits từ dataset hiện tại (chạy từ repo root):

```powershell
python processed/splits/make_splits.py
```

Sau đó chạy sanity để chắc loader đọc được `.npz` và CSV:

```powershell
python processed/train_utils/run_loader_sanity.py
```

## Train a TCN
Default settings work well for this dataset size and sequence length (~60 frames):

```powershell
python processed/train_utils/train_tcn.py --epochs 80 --batch_size 32 --dropout 0.3 --channels 64 --levels 3 --kernel_size 5
```

Key flags:
- `--train_csv --val_csv --test_csv`: Override split paths if needed.
- `--device`: `cuda` or `cpu` (auto-detects if CUDA is available).
- `--out_dir`: Output directory for checkpoints and metrics (default `processed/train_utils/outputs`).

Outputs:
- `tcn_YYYYMMDD_HHMMSS.pt`: Checkpoint with model state and config.
- `tcn_YYYYMMDD_HHMMSS.json`: Summary with config and final test metrics.

## Train per dialect (export one model per subset)
If you want a model that only targets a specific sign-language subset (e.g. `bac`, `nam`, `hoa-de`, `cần thơ`), you can filter by the `dialect` column in the split CSVs.

Example (North / miền Bắc):

```powershell
python processed/train_utils/train_tcn.py --dialect bac --epochs 80 --batch_size 32
```

This run will:
- Filter `train/val/test` rows to `dialect=bac`
- Build a *local* label mapping (so class indices are contiguous, macro-F1 is meaningful)
- Export files like:
	- `tcn_dialect-bac_YYYYMMDD_HHMMSS.pt`
	- `tcn_dialect-bac_YYYYMMDD_HHMMSS.json`

Notes:
- Default behavior is unchanged when you omit `--dialect`.
- Subset label maps are written under `processed/train_utils/outputs/subset_<tag>_<timestamp>/` and the checkpoint stores the path in `label_to_index_json`.

## Train per language (export one model per language)
If your dataset contains multiple languages, you can filter by `language` (or infer it from `label_key` if needed) and export a model per language.

Example (Vietnamese only):

```powershell
python processed/train_utils/train_tcn.py --filter_language vn --epochs 80 --batch_size 32
```

Notes:
- This creates a local label mapping for that language subset, so class indices are contiguous.
- You can combine language + dialect filters if you want an even smaller subset.

## Train all languages (one command)
To train one model per language automatically, use:

```powershell
python processed/train_utils/train_all_languages.py -- --epochs 80 --batch_size 32
```

## Train all dialects within each language
If you want *one model per dialect per language* (e.g. `vn/bac`, `vn/nam`, ...), run:

```powershell
python processed/train_utils/train_all_languages.py --by_dialect -- --epochs 80 --batch_size 32
```

Optional filters:
- Only certain languages:

```powershell
python processed/train_utils/train_all_languages.py --by_dialect --languages vn,en -- --epochs 80 --batch_size 32
```

- Only certain dialect names:

```powershell
python processed/train_utils/train_all_languages.py --by_dialect --dialects bac,nam -- --epochs 80 --batch_size 32
```

Options:
- Train only specific languages (in order):

```powershell
python processed/train_utils/train_all_languages.py --languages vn,en -- --epochs 80 --batch_size 32
```

- Skip languages that fail (e.g. too few classes):

```powershell
python processed/train_utils/train_all_languages.py --skip_failed -- --epochs 80 --batch_size 32
```

## Notes
- The trainer applies masked global average pooling over time to handle variable-length inputs.
- Early stopping monitors validation macro-F1 with patience 10.
- Learning rate uses cosine annealing; adjust `--epochs` to change schedule length.

## Check realtime ↔ training feature compatibility
Training code assumes features are already in the correct format. Realtime extraction currently uses raw MediaPipe landmarks (x/y/z) and concatenates `[left(21x3), right(21x3)]`.

To inspect how your dataset `.npz` features look (ranges, likely left/right ordering, whether x/y are in [0,1]):

```powershell
python processed/train_utils/check_preprocess_compat.py --csv processed/splits/train.csv --n 200
```
