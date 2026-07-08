from ultralytics import YOLO
import cv2
from paddleocr import PaddleOCR
import uuid
import time
from app.database.db import add_manual_review
from rapidfuzz import process
from app.database.db import add_unknown_vehicle
from app.database.db import (
    get_all_plate_numbers,
    get_vehicle_by_plate
)

# Load AI Models
model = YOLO("ai_models/best.pt")
ocr = PaddleOCR(lang="en",use_angle_cls=True)

def detect_plate(image_path):

    image = cv2.imread(image_path)

    results = model(image_path)

    boxes = results[0].boxes

    print("Detections:", len(boxes))

    if len(boxes) == 0:
        return None

    box = boxes[boxes.conf.argmax()]

    confidence = float(box.conf)

    x1, y1, x2, y2 = map(int, box.xyxy[0])

    cv2.rectangle(
        image,
        (x1, y1),
        (x2, y2),
        (0,255,0),
        3
    )

    filename = str(uuid.uuid4())

    annotated_path = f"processed/{filename}.jpg"

    crop_path = f"processed/{filename}_plate.jpg"

    cv2.imwrite(
        annotated_path,
        image
    )

    plate = image[y1:y2, x1:x2]
    plate = cv2.resize(
        plate,
        None,
        fx=3,
        fy=3,
        interpolation=cv2.INTER_CUBIC
    )

    cv2.imwrite(
        crop_path,
        plate
    )

    return {
        "cropped_path": crop_path,
        "annotated_path": annotated_path,
        "confidence": round(confidence*100,2)
    }
def detect_plate_from_frame(frame):

    results = model(frame)

    boxes = results[0].boxes

    if len(boxes) == 0:
        return None

    box = boxes[boxes.conf.argmax()]

    confidence = float(box.conf)

    x1, y1, x2, y2 = map(int, box.xyxy[0])

    cv2.rectangle(
        frame,
        (x1, y1),
        (x2, y2),
        (0,255,0),
        3
    )

    filename = str(uuid.uuid4())

    annotated_path = f"processed/{filename}.jpg"

    crop_path = f"processed/{filename}_plate.jpg"

    cv2.imwrite(
        annotated_path,
        frame
    )

    plate = frame[y1:y2, x1:x2]
    plate = cv2.resize(
        plate,
        None,
        fx=3,
        fy=3,
        interpolation=cv2.INTER_CUBIC
    )


    cv2.imwrite(
        crop_path,
        plate
    )

    return {

        "cropped_path": crop_path,

        "annotated_path": annotated_path,

        "confidence": round(confidence*100,2)

    }
def preprocess_plate(image_path):

    image = cv2.imread(image_path)

    if image is None:
        return image_path

    image = cv2.resize(
        image,
        None,
        fx=3,
        fy=3,
        interpolation=cv2.INTER_CUBIC
    )

    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)

    gray = cv2.bilateralFilter(gray,5,50,50)

    processed_path = image_path.replace(
        ".jpg",
        "_processed.jpg"
    )

    cv2.imwrite(processed_path, gray)

    return processed_path
def read_plate(cropped_plate_path):

    processed = preprocess_plate(cropped_plate_path)

    result = ocr.ocr(
        processed,cls=True
    )
    

    
    if not result:
        return None
    if result[0] is None:
        return None

    text = ""
    confidence = 0

    try:

        for item in result[0]:

            if item is None:
                continue

            text += item[1][0]

            confidence = max(
                confidence,
                item[1][1]
            )

    except Exception as e:

        print("PaddleOCR Parse Error:", e)
        return None

    text = "".join(
        ch for ch in text.upper()
        if ch.isalnum()
    )
    # Common OCR Corrections
    if len(text) >= 2:

        if text[0] == "1":
            text = "H" + text[1:]

        if text[0] == "I":
            text = "H" + text[1:]

    text = (
        text.replace("O", "0")
            .replace("Q", "0")
        )
    
    

    if len(text) < 6:
        print("Rejected OCR:", text)
        return None
    
    confidence = round(confidence * 100, 2)

    if confidence < 50:
        print("Low OCR Confidence:", confidence)
        return None

    return {

        "text": text,

        "confidence": confidence
    }
def match_plate(ocr_text):

    plates = get_all_plate_numbers()

    matches = process.extract(
        ocr_text,
        plates,
        limit=5
    )

    print("\n========== OCR Matching ==========")
    print("OCR :", ocr_text)

    for m in matches:
        print(m)

    if len(matches) == 0:
        return None

    best = matches[0]

    if best[1] < 65:

        return {
            "registered": False,
            "ocr_plate": ocr_text,
            "candidates": matches
        }

    return {

        "registered": True,

        "plate": best[0],

        "score": best[1],

        "candidates": matches

    }
def scan_anpr(image_path=None,frame=None):

    start = time.time()

    print("Starting ANPR Pipeline...")

    if frame is not None:

        detection = detect_plate_from_frame(frame)

    else:

        detection = detect_plate(image_path)

    if detection is None:
        return {
            "success": False,
            "message": "No Number Plate Detected"
        }

    ocr = read_plate(detection["cropped_path"])

    if ocr is None:
        return {
            "success": False,
            "message": "OCR Failed"
        }

    matched = match_plate(
    ocr["text"]
    )

    if matched is None:

        return {

            "success": False,

            "message": "Plate Matching Failed"

        }

    if not matched["registered"]:

        best = matched["candidates"][0]

    # Save Unknown Vehicle
        add_unknown_vehicle(

            matched["ocr_plate"],

            detection["annotated_path"],

            best[1]

        )

    # Save Manual Review
        add_manual_review(

            matched["ocr_plate"],

            best[0],

            best[1],

            detection["annotated_path"]

        )

        return {

            "success": False,

            "status": "UNKNOWN",

            "message": "Vehicle Not Registered",

            "ocr_plate": matched["ocr_plate"],

            "closest_match": best[0],

            "confidence": best[1],

            "processed_image": detection["annotated_path"]

        }

    vehicle = get_vehicle_by_plate(matched["plate"])

    if vehicle is None:
        return {
            "success": False,
            "message": "Vehicle Not Found in Database"
        }

    end = time.time()

    return {
        "success": True,
        "processing_time": round(end - start, 2),
        "yolo_confidence": detection["confidence"],
        "ocr_text": ocr["text"],
        "ocr_confidence": ocr["confidence"],
        "matched_plate": matched["plate"],
        "rapidfuzz_score": matched["score"],
        "annotated_image": detection["annotated_path"],
        "processed_image": detection["annotated_path"],
        "original_image": "/" + image_path,
        "cropped_plate": detection["cropped_path"],
        "vehicle": vehicle
    }