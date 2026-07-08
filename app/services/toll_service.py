def calculate_toll(vehicle_type):

    toll_rates = {

        "Car": 50,

        "SUV": 80,

        "Bus": 120,

        "Truck": 150

    }

    return toll_rates.get(
        vehicle_type,
        50
    )