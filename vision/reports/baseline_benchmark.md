# Baseline YOLO Evaluation Report

- **Weights:** `vision/weights/best.pt`
- **Split:** `test`
- **Hardware:** `NVIDIA GeForce GTX 1050 Ti`

## Accuracy Metrics

| Class | Precision | Recall | F1-Score | mAP@50 | mAP@50-95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| **All** | 0.6642 | 0.6181 | 0.6403 | 0.6758 | 0.3649 |
| flame | 0.6414 | 0.5735 | 0.6055 | 0.6394 | 0.3201 |
| smoke | 0.6871 | 0.6627 | 0.6747 | 0.7123 | 0.4096 |

## Inference Speed (NFR-1 Benchmark)

- **Average Latency:** `13.42 ms/frame`
- **Throughput:** `74.54 FPS` (NFR-1 >= 15 FPS: `PASS`, Target >= 20 FPS: `PASS`)
