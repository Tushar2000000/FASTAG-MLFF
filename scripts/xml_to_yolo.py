import os
import random
import shutil
import xml.etree.ElementTree as ET

# ========= CHANGE ONLY THIS =========
SOURCE = "/Users/tusharmendiratta/.cache/kagglehub/datasets/saisirishan/indian-vehicle-dataset/versions/1"
DEST = "datasets/license_plate_final"
# ====================================

random.seed(42)

os.makedirs(f"{DEST}/images/train", exist_ok=True)
os.makedirs(f"{DEST}/images/val", exist_ok=True)
os.makedirs(f"{DEST}/images/test", exist_ok=True)

os.makedirs(f"{DEST}/labels/train", exist_ok=True)
os.makedirs(f"{DEST}/labels/val", exist_ok=True)
os.makedirs(f"{DEST}/labels/test", exist_ok=True)

pairs = []

for root, dirs, files in os.walk(SOURCE):
    for file in files:

        if file.endswith(".xml"):

            xml_path = os.path.join(root, file)

            image = None

            for ext in [".jpg", ".jpeg", ".png"]:

                p = os.path.join(root, file.replace(".xml", ext))

                if os.path.exists(p):
                    image = p
                    break

            if image:
                pairs.append((xml_path, image))

print("Total annotated images:", len(pairs))

random.shuffle(pairs)

n = len(pairs)

train = pairs[:int(0.8*n)]
val   = pairs[int(0.8*n):int(0.9*n)]
test  = pairs[int(0.9*n):]

splits = {
    "train": train,
    "val": val,
    "test": test
}

for split, data in splits.items():

    for xml_path, image_path in data:

        tree = ET.parse(xml_path)

        root = tree.getroot()

        size = root.find("size")

        w = int(size.find("width").text)
        h = int(size.find("height").text)

        txt = []

        for obj in root.findall("object"):

            box = obj.find("bndbox")

            xmin = float(box.find("xmin").text)
            ymin = float(box.find("ymin").text)
            xmax = float(box.find("xmax").text)
            ymax = float(box.find("ymax").text)

            xc = ((xmin+xmax)/2)/w
            yc = ((ymin+ymax)/2)/h
            bw = (xmax-xmin)/w
            bh = (ymax-ymin)/h

            txt.append(f"0 {xc} {yc} {bw} {bh}")

        img_name = os.path.basename(image_path)

        shutil.copy(
            image_path,
            f"{DEST}/images/{split}/{img_name}"
        )

        label_name = img_name.rsplit(".",1)[0] + ".txt"

        with open(
            f"{DEST}/labels/{split}/{label_name}",
            "w"
        ) as f:
            f.write("\n".join(txt))

print("DONE")