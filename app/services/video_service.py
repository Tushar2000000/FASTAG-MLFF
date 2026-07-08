import cv2
import os
import uuid

from ultralytics import YOLO

from app.services.anpr_service import read_plate, match_plate
from app.database.db import deduct_toll
from app.database.db import get_vehicle_by_plate
from app.services.toll_service import calculate_toll
from app.database.db import (
    add_unknown_vehicle,
    add_manual_review
)
# Load YOLO Model
model = YOLO("ai_models/best.pt")

# Store processed vehicle IDs
processed_plates = set()
processed_track_ids = set()

best_plate_images = {}
last_plate = ""
last_owner = ""
last_balance = ""
last_message = ""
def process_video(video_path):
    global matched_count, violation_count

    matched_count = 0
    violation_count = 0
    last_plate = ""
    last_owner = ""
    last_balance = ""
    last_message = ""

    processed_plates.clear()
    processed_track_ids.clear()
    best_plate_images.clear()

    cap = cv2.VideoCapture(video_path)

    if not cap.isOpened():
        return {
            "success": False,
            "message": "Cannot Open Video"
        }

    total_frames = 0

    fps = cap.get(cv2.CAP_PROP_FPS)

    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

    os.makedirs("processed_video", exist_ok=True)

    output_name = f"{uuid.uuid4()}.mp4"

    output_path = os.path.join(
        "processed_video",
        output_name
    )

    writer = cv2.VideoWriter(
        output_path,
        cv2.VideoWriter_fourcc(*"mp4v"),
        fps,
        (width, height)
    )

    while True:

        ret, frame = cap.read()

        if not ret:
            break

        total_frames += 1

        # Frame Counter
        cv2.putText(
            frame,
            f"Frame : {total_frames}",
            (20, 40),
            cv2.FONT_HERSHEY_SIMPLEX,
            1,
            (0, 255, 0),
            2
        )

        # ===============================
        # Virtual Toll Line
        # ===============================

        line_y = height // 2

        cv2.line(
            frame,
            (0, line_y),
            (width, line_y),
            (0, 0, 255),
            3
        )

        cv2.putText(
            frame,
            "MLFF Toll Line",
            (20, line_y - 10),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.8,
            (0, 0, 255),
            2
        )

        # ===============================
        # YOLO Tracking
        # ===============================

        results = model.track(
            frame,
            persist=True,
            conf=0.60,
            verbose=False
        )

        boxes = results[0].boxes

        if boxes is not None:

            for box in boxes:
                if box.id is None:
                    continue
                track_id = int(box.id)

                

                

                x1, y1, x2, y2 = map(
                    int,
                    box.xyxy[0]
                )

                conf = float(box.conf)
                # Ignore weak detections
                if conf < 0.50:
                    continue


                class_name = "License Plate"

                # Draw Bounding Box
                cv2.rectangle(
                    frame,
                    (x1, y1),
                    (x2, y2),
                    (0, 255, 0),
                    2
                )

                # Draw Label
                cv2.putText(
                    frame,
                    f"{class_name} | ID:{track_id} | {conf:.2f}",
                    (x1, y1 - 10),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.6,
                    (0, 255, 0),
                    2
                )

                # ===============================
                # Vehicle Crossed Toll Line
                # ===============================

                center_y = (y1 + y2) // 2


                if center_y > line_y + 80 and track_id not in processed_track_ids:

                

                      

                    x1 = max(0, x1)
                    y1 = max(0, y1)
                    x2 = min(width, x2)
                    y2 = min(height, y2)

                    pad_x = max(80, int((x2 - x1) * 0.50))
                    pad_y = max(60, int((y2 - y1) * 0.50))

                    x1 = max(0, x1 - pad_x)
                    y1 = max(0, y1 - pad_y)

                    x2 = min(width, x2 + pad_x)
                    y2 = min(height, y2 + pad_y)
                    frame_copy = frame.copy()
                    vehicle_crop = frame_copy[y1:y2, x1:x2]
                    vehicle_crop = cv2.resize(
                        vehicle_crop,
                        None,
                        fx=2,
                        fy=2,
                        interpolation=cv2.INTER_CUBIC
                    )
                    gray = cv2.cvtColor(vehicle_crop, cv2.COLOR_BGR2GRAY)

                    clahe = cv2.createCLAHE(
                        clipLimit=2.0,
                        tileGridSize=(8, 8)
                    )

                    gray = clahe.apply(gray)

                    vehicle_crop = cv2.cvtColor(
                        gray,
                        cv2.COLOR_GRAY2BGR
                    )

                    area = (x2 - x1) * (y2 - y1)

                    if (
                        track_id not in best_plate_images or
                        area > best_plate_images[track_id]["area"]
                    ):
                        best_plate_images[track_id] = {
                            "area": area,
                            "image": vehicle_crop.copy()
                        }
                    best_crop = best_plate_images[track_id]["image"]

                    if best_crop.shape[0] < 30 or best_crop.shape[1] < 80:
                        print("Plate too small")
                        violation_count += 1
                        processed_track_ids.add(track_id)
                        continue
                    print("Crop Box:", x1, y1, x2, y2)

                    crop_path = f"processed_video/{track_id}.jpg"

                    cv2.imwrite(
                        crop_path,
                        vehicle_crop
                    )
                    print(best_plate_images[track_id]["image"].shape)
                    

                    
                    ocr = read_plate(crop_path)

                    if ocr is None:

                        print("OCR Failed")
                        violation_count += 1
                        processed_track_ids.add(track_id)

                        continue

                    print("OCR Text :", ocr["text"])

                    matched = match_plate(ocr["text"])

                    if matched is None:
                        

                        print("Matching Failed")
                        violation_count += 1
                        processed_track_ids.add(track_id)

                        continue

                    if not matched["registered"]:
                        violation_count += 1
                        best = matched["candidates"][0]
                        add_unknown_vehicle( matched["ocr_plate"],crop_path, best[1])
                        add_manual_review(matched["ocr_plate"],best[0],best[1],crop_path)
                        last_plate = matched["ocr_plate"]
                        last_owner = "UNKNOWN"
                        last_balance = "-"
                        last_message = "VIOLATION"

                        print("Vehicle Added To Manual Review")
                        processed_track_ids.add(track_id)

                        continue

                    plate = matched["plate"]

                    if plate in processed_plates:

                        continue
                    
                    processed_track_ids.add(track_id)

                    processed_plates.add(plate)
                    matched_count += 1

                    vehicle = get_vehicle_by_plate(plate)

                    if vehicle is None:

                        print("Vehicle Not Found")

                        continue

                    print("=" * 60)
                    print("Matched Plate :", plate)
                    print("Owner :", vehicle["owner_name"])
                    print("=" * 60)

                    

                    toll_amount = calculate_toll(
                        vehicle["vehicle_type"]
                    )
                    toll_result = deduct_toll(
                        vehicle["plate_number"],
                        toll_amount
                    )
                    last_plate = vehicle["plate_number"]

                    last_owner = vehicle["owner_name"]

                    if toll_result["success"]:

                        last_balance = toll_result["remaining_balance"]

                    else:

                        last_balance = vehicle["balance"]



                    last_message = toll_result["message"]

                    print("=" * 60)
                    print("TOLL RESULT")
                    print(toll_result)
                    print("=" * 60)

        cv2.putText(
            frame,
            f"Plate : {last_plate}",
            (20, 200),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.7,
            (255, 255, 255),
            2
        )

        cv2.putText(
            frame,
            f"Owner : {last_owner}",
            (20, 230),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.7,
            (255, 255, 255),
            2
        )

        cv2.putText(
            frame,
            f"Balance : {last_balance}",
            (20, 260),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.7,
            (0, 255, 0),
            2
        )

        cv2.putText(
            frame,
            last_message,
            (20, 290),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.7,
            (0, 255, 255),
            2
        )
        writer.write(frame)

    cap.release()
    writer.release()

    return {

        "success": True,

        "total_frames": total_frames,

        "fps": round(fps, 2),

        "resolution": f"{width}x{height}",
        "matched": matched_count,
        "violations": violation_count,

        "processed_video": output_path

    }