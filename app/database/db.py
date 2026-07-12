from sqlalchemy import create_engine
from sqlalchemy import text
import os

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://localhost/fastag_mlff"
)
engine = create_engine(DATABASE_URL)
def get_all_vehicles():

    with engine.connect() as connection:

        result = connection.execute(
            text("""
                SELECT
                    v.vehicle_id,
                    v.plate_number,
                    v.owner_name,
                    v.vehicle_type,
                    v.brand,
                    v.model,
                    v.color,
                    f.fastag_number,
                    f.balance,
                    f.status
                FROM vehicles v
                LEFT JOIN fastags f
                ON v.vehicle_id = f.vehicle_id
            """)
        )

        vehicles = []

        for row in result:

            vehicles.append({

                "vehicle_id": row[0],
                "plate_number": row[1],
                "owner_name": row[2],
                "vehicle_type": row[3],
                "brand": row[4],
                "model": row[5],
                "color": row[6],
                "fastag_number": row[7],
                "balance": float(row[8]) if row[8] else 0,
                "status": row[9]

            })

        return vehicles

def add_vehicle(
    plate_number,
    owner_name,
    vehicle_type,
    brand,
    model,
    color,
    phone_number,
    balance
):

    with engine.begin() as connection:

        result = connection.execute(
            text("""
                INSERT INTO vehicles
                (
                    plate_number,
                    owner_name,
                    vehicle_type,
                    brand,
                    model,
                    color,phone_number
                )
                VALUES
                (
                    :plate_number,
                    :owner_name,
                    :vehicle_type,
                    :brand,
                    :model,
                    :color,
                    :phone_number
                )
                RETURNING vehicle_id
            """),
            {
                "plate_number": plate_number,
                "owner_name": owner_name,
                "vehicle_type": vehicle_type,
                "brand": brand,
                "model": model,
                "color": color,
                "phone_number": phone_number
            }
        )

        vehicle_id = result.fetchone()[0]

        fastag_number = f"FT{vehicle_id:04d}"

        connection.execute(
            text("""
                INSERT INTO fastags
                (
                    vehicle_id,
                    fastag_number,
                    balance,
                    status
                )
                VALUES
                (
                    :vehicle_id,
                    :fastag_number,
                    :balance,
                    :status
                )
            """),
            {
                "vehicle_id": vehicle_id,
                "fastag_number": fastag_number,
                "balance": balance,
                "status": "ACTIVE"
            }
        )

        connection.commit()

        return {
            "success": True,
            "vehicle_id": vehicle_id,
            "fastag_number": fastag_number,
            "balance": balance,
            "message": "Vehicle Added Successfully"
        }

def get_fastag_details(plate_number):

    with engine.connect() as connection:

        result = connection.execute(
            text("""
                SELECT
                    v.plate_number,
                    f.fastag_number,
                    f.balance
                FROM vehicles v
                JOIN fastags f
                ON v.vehicle_id = f.vehicle_id
                WHERE v.plate_number = :plate_number
            """),
            {
                "plate_number": plate_number
            }
        )

        row = result.fetchone()

        if row:

            return {
                "plate_number": row[0],
                "fastag_number": row[1],
                "balance": float(row[2])
            }

        return {
            "message": "FASTag Not Found"
        }

def deduct_toll(
    plate_number,
    toll_amount
):

    with engine.connect() as connection:

        result = connection.execute(
            text("""
                SELECT
                    f.balance,
                    v.vehicle_id
                FROM vehicles v
                JOIN fastags f
                ON v.vehicle_id = f.vehicle_id
                WHERE v.plate_number = :plate_number
            """),
            {
                "plate_number": plate_number
            }
        )

        row = result.fetchone()

        if not row:

            return {
                "message": "Vehicle Not Found"
            }

        current_balance = float(row[0])

        vehicle_id = row[1]

        if current_balance < toll_amount:

             connection.execute(
                text("""
                     INSERT INTO violations
                    (
                    vehicle_id,
                    reason
                    )
                    VALUES
                    (
                     :vehicle_id,
                     :reason
                     )
                """),
                {
                    "vehicle_id": vehicle_id,
                    "reason": "Insufficient Balance"
                }
            )

             connection.commit()

             return {
                "success": False,
                "message": "Insufficient Balance",
                "previous_balance": current_balance,
                "required_amount": toll_amount,
                "violation_created": True
      }

        new_balance = current_balance - toll_amount

        connection.execute(
            text("""
                UPDATE fastags
                SET balance = :balance
                WHERE vehicle_id = :vehicle_id
            """),
            {
                "balance": new_balance,
                "vehicle_id": vehicle_id
            }
        )

        connection.execute(
            text("""
                INSERT INTO transactions
                (
                    vehicle_id,
                    amount
                )
                VALUES
                (
                    :vehicle_id,
                    :amount
                )
            """),
            {
                "vehicle_id": vehicle_id,
                "amount": toll_amount
            }
        )

        connection.commit()

        return{

             "success":True,

            "previous_balance":current_balance,

            "toll_amount":toll_amount,

            "remaining_balance":new_balance,

            "message":"Toll Deducted Successfully"

        }
def get_all_plate_numbers():

    with engine.connect() as connection:

        result = connection.execute(
            text("""
                SELECT plate_number
                FROM vehicles
            """)
        )

        return [row[0] for row in result]
def get_vehicle_by_plate(plate_number):

    with engine.connect() as connection:

        result = connection.execute(
            text("""
                SELECT
                    v.plate_number,
                    v.owner_name,
                    v.vehicle_type,
                    v.brand,
                    v.model,
                    v.color,
                    v.phone_number,
                    f.fastag_number,
                    f.balance,
                    f.status
                FROM vehicles v
                JOIN fastags f
                ON v.vehicle_id=f.vehicle_id
                WHERE v.plate_number=:plate
            """),
            {
                "plate":plate_number
            }
        )

        row=result.fetchone()

        if row:

            return{

                "plate_number":row[0],
                "owner_name":row[1],
                "vehicle_type":row[2],
                "brand":row[3],
                "model":row[4],
                "color":row[5],
                "phone_number": row[6],
                "fastag_number":row[7],
                "balance":float(row[8]),
                "status":row[9]

            }

        return None
def get_fastag_by_number(fastag_number):

    with engine.connect() as connection:

        result = connection.execute(
            text("""
                SELECT

                    v.plate_number,
                    v.owner_name,
                    v.vehicle_type,
                    v.brand,
                    v.model,
                    v.color,
                    v.phone_number,

                    f.fastag_number,
                    f.balance,
                    f.status

                FROM vehicles v

                JOIN fastags f
                ON v.vehicle_id = f.vehicle_id

                WHERE f.fastag_number = :fastag_number
            """),
            {
                "fastag_number": fastag_number
            }
        )

        row = result.fetchone()

        if row:

            return {

                "plate_number": row[0],

                "owner_name": row[1],

                "vehicle_type": row[2],

                "brand": row[3],

                "model": row[4],

                "color": row[5],

                "phone_number": row[6],

                "fastag_number": row[7],

                "balance": float(row[8]),

                "status": row[9]

            }

        return None
def get_total_revenue():

    with engine.connect() as connection:

        result = connection.execute(
            text("""
                SELECT COALESCE(
                    SUM(amount),
                    0
                )
                FROM transactions
            """)
        )

        revenue = result.scalar()

        return float(revenue)
def get_total_transactions():

    with engine.connect() as connection:

        result = connection.execute(
            text("""
                SELECT COUNT(*)
                FROM transactions
            """)
        )

        return result.scalar()
def get_total_vehicles():

    with engine.connect() as connection:

        result = connection.execute(
            text("""
                SELECT COUNT(*)
                FROM vehicles
            """)
        )

        return result.scalar()
def get_total_violations():

    with engine.connect() as connection:

        result = connection.execute(
            text("""
                SELECT COUNT(*)
                FROM violations
            """)
        )

        return result.scalar()
def get_recent_transactions():

    with engine.connect() as connection:

        result = connection.execute(
            text("""
                SELECT
                    v.plate_number,
                    t.amount,
                    (t.transaction_time AT TIME ZONE 'UTC' AT TIME ZONE 'Asia/Kolkata') AS ist_time
                FROM transactions t
                JOIN vehicles v
                ON t.vehicle_id = v.vehicle_id
                ORDER BY t.transaction_time DESC
                LIMIT 5000
            """)
        )

        transactions = []

        for row in result:

            transactions.append({
                "plate_number": row[0],
                "amount": float(row[1]),
                # transaction_time is stored as a naive TIMESTAMP written by
                # Postgres' CURRENT_TIMESTAMP, which is UTC wall-clock time
                # (the standard default for a Docker Postgres instance with
                # no TZ override). "AT TIME ZONE 'UTC' AT TIME ZONE
                # 'Asia/Kolkata'" is the single, correct conversion from
                # that naive-UTC value to IST wall-clock time -- do not add
                # a second offset anywhere else in the stack.
                "time": row[2].strftime("%d %b %Y, %I:%M %p") if row[2] else str(row[2])
            })

        return transactions
def get_recent_violations():

    with engine.connect() as connection:

        result = connection.execute(
            text("""
                SELECT
                    COALESCE(v.plate_number, vl.plate_number) AS plate_number,
                    vl.reason,
                    (vl.created_at AT TIME ZONE 'UTC' AT TIME ZONE 'Asia/Kolkata') AS ist_time
                FROM violations vl
                LEFT JOIN vehicles v
                ON vl.vehicle_id = v.vehicle_id
                ORDER BY vl.created_at DESC
                LIMIT 5000
            """)
        )

        violations = []

        for row in result:

            violations.append({
                "plate_number": row[0],
                "reason": row[1],
                "time": row[2].strftime("%d %b %Y, %I:%M %p") if row[2] else str(row[2])
            })

        return violations
    
def get_daily_revenue():

    with engine.connect() as connection:

        result = connection.execute(
            text("""
                SELECT
                    DATE(transaction_time AT TIME ZONE 'UTC' AT TIME ZONE 'Asia/Kolkata') AS day,
                    SUM(amount) AS revenue
                FROM transactions
                GROUP BY DATE(transaction_time AT TIME ZONE 'UTC' AT TIME ZONE 'Asia/Kolkata')
                ORDER BY day
            """)
        )

        labels = []
        values = []

        for row in result:

            labels.append(row[0].strftime("%d %b %Y"))
            values.append(float(row[1]))

        return {
            "labels": labels,
            "values": values
        }
from sqlalchemy import text

def initialize_database():

    with engine.connect() as connection:

        # ---------------- VEHICLES ----------------

        connection.execute(text("""
        CREATE TABLE IF NOT EXISTS vehicles(
            vehicle_id SERIAL PRIMARY KEY,
            plate_number VARCHAR(20) UNIQUE,
            owner_name VARCHAR(100),
            vehicle_type VARCHAR(30),
            brand VARCHAR(50),
            model VARCHAR(50),
            color VARCHAR(30),
            phone_number VARCHAR(15)
        );
        """))

        # ---------------- FASTAGS ----------------

        connection.execute(text("""
        CREATE TABLE IF NOT EXISTS fastags(
            fastag_id SERIAL PRIMARY KEY,
            vehicle_id INT REFERENCES vehicles(vehicle_id),
            fastag_number VARCHAR(50) UNIQUE,
            balance DECIMAL(10,2),
            status VARCHAR(20)
        );
        """))

        # ---------------- TRANSACTIONS ----------------

        connection.execute(text("""
        CREATE TABLE IF NOT EXISTS transactions(
            transaction_id SERIAL PRIMARY KEY,
            vehicle_id INT REFERENCES vehicles(vehicle_id),
            amount DECIMAL(10,2),
            transaction_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """))

        # ---------------- VIOLATIONS ----------------

        connection.execute(text("""
        CREATE TABLE IF NOT EXISTS violations(
            violation_id SERIAL PRIMARY KEY,
            vehicle_id INT REFERENCES vehicles(vehicle_id),
            reason TEXT,
            status VARCHAR(20) DEFAULT 'PENDING',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            plate_number VARCHAR(20)
        );
        """))

        # Additive, non-destructive migration for already-existing
        # databases that were created before the plate_number column
        # existed. Nullable, so existing rows are untouched. This lets a
        # violation be recorded even when there is no matching vehicles
        # row to attach vehicle_id to (a genuinely unregistered plate).
        connection.execute(text("""
        ALTER TABLE violations ADD COLUMN IF NOT EXISTS plate_number VARCHAR(20);
        """))

        # ---------------- SCAN HISTORY ----------------

        connection.execute(text("""
        CREATE TABLE IF NOT EXISTS scan_history(
            history_id SERIAL PRIMARY KEY,
            plate_number VARCHAR(20),
            ocr_text TEXT,
            matched_plate VARCHAR(20),
            yolo_confidence FLOAT,
            ocr_confidence FLOAT,
            processing_time FLOAT,
            image_path TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """))

        # ---------------- UNKNOWN VEHICLES ----------------

        connection.execute(text("""
        CREATE TABLE IF NOT EXISTS unknown_vehicles(
            id SERIAL PRIMARY KEY,
            ocr_plate VARCHAR(30),
            image_path TEXT,
            confidence FLOAT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """))

        # ---------------- MANUAL REVIEWS ----------------

        connection.execute(text("""
        CREATE TABLE IF NOT EXISTS manual_reviews(
            id SERIAL PRIMARY KEY,
            ocr_plate VARCHAR(30),
            matched_plate VARCHAR(30),
            confidence FLOAT,
            image_path TEXT,
            status VARCHAR(20) DEFAULT 'PENDING',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """))

        connection.commit()

    print("Database Initialized")


def seed_database():

    with engine.begin() as connection:

        count = connection.execute(
            text("SELECT COUNT(*) FROM vehicles")
        ).scalar()

        if count > 0:
            print("Database already seeded")
            return

        # Insert Vehicles
        connection.execute(text("""
            INSERT INTO vehicles
            (plate_number, owner_name, vehicle_type, brand, model, color,phone_number)
            VALUES
            ('DL3CAB1234','Tushar','SUV','Toyota','Fortuner','White','8076692154'),
            ('HR26AB1234','Rahul','Car','Ford','EcoSport','White','8076692154'),
            ('DL8CAF4321','Aman','Car','Honda','City','Silver','8076692154'),
            ('HR51S6666','Tushar Mendiratta','Car','Mahindra','Scorpio-N','Black','8076692154'),
            ('HR51J7777','Shekhar','Car','Hyundai','Creta','Black','8076692154'),
            ('HR26FJ3075','Khushi','Car','Maruti Suzuki','Brezza','White','8076692154')
        """))

        # Get actual generated IDs
        ids = connection.execute(text("""
            SELECT vehicle_id
            FROM vehicles
            ORDER BY vehicle_id
        """)).fetchall()

        v1 = ids[0][0]
        v2 = ids[1][0]
        v3 = ids[2][0]
        v4 = ids[3][0]
        v5 = ids[4][0]
        v6 = ids[5][0]

        # Insert FASTags
        connection.execute(
            text("""
            INSERT INTO fastags
            (vehicle_id, fastag_number, balance, status)
            VALUES
            (:v1,'FT0001',500,'ACTIVE'),
            (:v2,'FT0002',150,'ACTIVE'),
            (:v3,'FT0003',50,'ACTIVE'),
            (:v4,'FT0004',200,'ACTIVE'),
            (:v5,'FT0005',100,'ACTIVE'),
            (:v6,'FT0006',300,'ACTIVE')
            """),
            {"v1": v1, "v2": v2, "v3": v3, "v4": v4, "v5": v5, "v6": v6},
        )



        print("Sample Data Inserted Successfully")
        
from sqlalchemy import text

def create_violation(plate_number, reason):

    with engine.connect() as connection:

        result = connection.execute(
            text("""
                SELECT vehicle_id
                FROM vehicles
                WHERE plate_number=:plate
            """),
            {
                "plate": plate_number
            }
        )

        row = result.fetchone()

        if row is None:

            return

        connection.execute(
            text("""
                INSERT INTO violations
                (
                    vehicle_id,
                    reason
                )
                VALUES
                (
                    :vehicle_id,
                    :reason
                )
            """),
            {
                "vehicle_id": row[0],
                "reason": reason
            }
        )

        connection.commit()


def create_unregistered_violation(plate_number, reason):
    """
    Persists a violation for a plate that has NO matching row in
    vehicles (a genuinely unregistered vehicle). create_violation()
    above requires an existing vehicle_id and is left untouched for its
    existing callers (e.g. the insufficient-balance violation path in
    deduct_toll()) -- it would silently no-op for an unregistered plate
    since there is no vehicle_id to attach to. This function instead
    stores vehicle_id as NULL and writes the raw OCR'd plate text into
    the additive `plate_number` column, so get_recent_violations() can
    still surface it via COALESCE(v.plate_number, vl.plate_number).
    """

    with engine.connect() as connection:

        connection.execute(
            text("""
                INSERT INTO violations
                (
                    vehicle_id,
                    reason,
                    plate_number
                )
                VALUES
                (
                    NULL,
                    :reason,
                    :plate_number
                )
            """),
            {
                "reason": reason,
                "plate_number": plate_number
            }
        )

        connection.commit()


def search_vehicle(plate_number):

    with engine.connect() as connection:

        result = connection.execute(
            text("""
                SELECT
                    v.plate_number,
                    v.owner_name,
                    v.vehicle_type,
                    v.brand,
                    v.model,
                    v.color,
                    f.fastag_number,
                    f.balance,
                    f.status
                FROM vehicles v
                JOIN fastags f
                ON v.vehicle_id = f.vehicle_id
                WHERE v.plate_number = :plate
            """),
            {
                "plate": plate_number
            }
        )

        row = result.fetchone()

        if row is None:
            return None

        return {
            "plate_number": row[0],
            "owner_name": row[1],
            "vehicle_type": row[2],
            "brand": row[3],
            "model": row[4],
            "color": row[5],
            "fastag_number": row[6],
            "balance": float(row[7]),
            "status": row[8]
        }
def recharge_fastag(plate_number, amount):

    with engine.connect() as connection:

        result = connection.execute(
            text("""
                UPDATE fastags
                SET balance = balance + :amount
                WHERE vehicle_id = (
                    SELECT vehicle_id
                    FROM vehicles
                    WHERE plate_number = :plate
                )
                RETURNING balance
            """),
            {
                "plate": plate_number,
                "amount": amount
            }
        )

        row = result.fetchone()

        connection.commit()

        if row is None:

            return {
                "success": False,
                "message": "Vehicle Not Found"
            }

        return {
            "success": True,
            "new_balance": float(row[0])
        }

def delete_vehicle(plate_number):

    with engine.connect() as connection:

        vehicle = connection.execute(
            text("""
                SELECT vehicle_id
                FROM vehicles
                WHERE plate_number=:plate
            """),
            {"plate": plate_number}
        ).fetchone()

        if vehicle is None:
            return {
                "success": False,
                "message": "Vehicle Not Found"
            }

        vehicle_id = vehicle[0]

        connection.execute(
            text("DELETE FROM violations WHERE vehicle_id=:id"),
            {"id": vehicle_id}
        )

        connection.execute(
            text("DELETE FROM transactions WHERE vehicle_id=:id"),
            {"id": vehicle_id}
        )

        connection.execute(
            text("DELETE FROM fastags WHERE vehicle_id=:id"),
            {"id": vehicle_id}
        )

        connection.execute(
            text("DELETE FROM vehicles WHERE vehicle_id=:id"),
            {"id": vehicle_id}
        )

        connection.commit()

        return {
            "success": True,
            "message": "Vehicle Deleted Successfully"
        }
def update_vehicle(
    plate_number,
    owner_name,
    vehicle_type,
    brand,
    model,
    color
):

    with engine.connect() as connection:

        connection.execute(
            text("""
                UPDATE vehicles
                SET
                    owner_name=:owner,
                    vehicle_type=:type,
                    brand=:brand,
                    model=:model,
                    color=:color
                WHERE plate_number=:plate
            """),
            {
                "owner": owner_name,
                "type": vehicle_type,
                "brand": brand,
                "model": model,
                "color": color,
                "plate": plate_number
            }
        )

        connection.commit()

        return {
            "success": True,
            "message": "Vehicle Updated Successfully"
        }
        
def save_scan_history(

plate_number,
ocr_text,
matched_plate,
yolo_confidence,
ocr_confidence,
processing_time,
image_path

):

    with engine.connect() as connection:

        connection.execute(

            text("""

            INSERT INTO scan_history(

            plate_number,

            ocr_text,

            matched_plate,

            yolo_confidence,

            ocr_confidence,

            processing_time,

            image_path

            )

            VALUES(

            :plate,

            :ocr,

            :match,

            :yolo,

            :ocrconf,

            :time,

            :img

            )

            """),

            {

                "plate":plate_number,

                "ocr":ocr_text,

                "match":matched_plate,

                "yolo":yolo_confidence,

                "ocrconf":ocr_confidence,

                "time":processing_time,

                "img":image_path

            }

        )

        connection.commit()
def get_scan_history():

    with engine.connect() as connection:

        result=connection.execute(text("""

        SELECT *

        FROM scan_history

        ORDER BY created_at DESC

        LIMIT 20

        """))

        history=[]

        for row in result:

            history.append(dict(row._mapping))

        return history
    
def add_manual_review(

    ocr_plate,
    matched_plate,
    confidence,
    image_path

):

    with engine.connect() as connection:

        connection.execute(

            text("""

            INSERT INTO manual_reviews

            (

                ocr_plate,

                matched_plate,

                confidence,

                image_path

            )

            VALUES

            (

                :ocr,

                :matched,

                :confidence,

                :image

            )

            """),

            {

                "ocr":ocr_plate,

                "matched":matched_plate,

                "confidence":confidence,

                "image":image_path

            }

        )

        connection.commit()
def add_unknown_vehicle(

    ocr_plate,
    image_path,
    confidence

):

    with engine.connect() as connection:

        connection.execute(

            text("""

            INSERT INTO unknown_vehicles

            (

                ocr_plate,

                image_path,

                confidence

            )

            VALUES

            (

                :ocr,

                :image,

                :confidence

            )

            """),

            {

                "ocr":ocr_plate,

                "image":image_path,

                "confidence":confidence

            }

        )

        connection.commit()