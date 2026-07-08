from ultralytics import YOLO
import cv2

model = YOLO("yolov8n.pt")

results = model("data/Capture.jpg")

annotated_image = results[0].plot()

cv2.imwrite(
    "data/output.jpg",
    annotated_image
)

print("Output Saved")