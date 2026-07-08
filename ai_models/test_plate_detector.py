from ultralytics import YOLO

model = YOLO("/Users/tusharmendiratta/runs/detect/train-2/weights/best.pt")

results = model(
    "data/cartest.jpeg",
    conf=0.05
)

print(results[0].boxes)
print("Detections:", len(results[0].boxes))

results[0].save(filename="data/output_plate.jpg")