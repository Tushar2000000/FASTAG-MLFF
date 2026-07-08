from ultralytics import YOLO
import cv2
import easyocr

model = YOLO(
    "/Users/tusharmendiratta/runs/detect/train-3/weights/best.pt"
)

reader = easyocr.Reader(['en'])

image_path = "data/cartest.jpeg"

image = cv2.imread(image_path)

results = model(image_path)

boxes = results[0].boxes

print("Detections:", len(boxes))

if len(boxes) > 0:

    box = boxes[0]

    x1, y1, x2, y2 = map(
        int,
        box.xyxy[0]
    )

    # Crop plate
    plate = image[y1:y2, x1:x2]


    # Save processed plate
    cv2.imwrite(
        "data/cropped_plate.jpg",plate
    )

    # OCR
    ocr_result = reader.readtext(
        "data/cropped_plate.jpg"
    )

    print("\nOCR Output:")
    print(ocr_result)

    # Extract text only
    if len(ocr_result) > 0:

        detected_text = ocr_result[0][1]

        print("\nDetected Plate:")
        print(detected_text)

else:

    print("No Plate Detected")

