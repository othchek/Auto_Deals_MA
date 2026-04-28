"""Pure-function tests for scraper.utils.parsing.

These need no DB and run in milliseconds. They guard the most fragile
piece of the pipeline: text → typed fields. If these break, the ML model
trains on garbage.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from models.car import BodyType, Condition, FuelType, Transmission
from scraper.utils.parsing import (
    looks_like_rental_or_service,
    normalize_city,
    parse_body_type,
    parse_brand_and_model,
    parse_condition,
    parse_fuel,
    parse_mileage,
    parse_price,
    parse_transmission,
    parse_year,
)


def test_parse_price():
    assert parse_price("85 000 DH") == 85000
    assert parse_price("150,000 MAD") == 150000
    assert parse_price("75.000") == 75000
    assert parse_price("Prix à débattre") is None
    assert parse_price(None) is None
    assert parse_price("0 DH") is None
    assert parse_price("1 200 000 DH") == 1200000


def test_parse_year():
    assert parse_year("Renault Clio 2018") == 2018
    assert parse_year("Mercedes 2020 modèle 2021") == 2021
    assert parse_year("vendue en 1995") == 1995
    assert parse_year("3000 limited") is None
    assert parse_year(None) is None
    # Future year is plausible (mfg dates leak ahead)
    from datetime import datetime
    assert parse_year(f"Audi Q5 {datetime.now().year + 1}") is not None


def test_parse_mileage():
    assert parse_mileage("150 000 km") == 150000
    assert parse_mileage("150000 km") == 150000
    assert parse_mileage("150,000 KM") == 150000
    assert parse_mileage("150K km") == 150000
    assert parse_mileage("0 km") is None  # 0 is rejected (sanity)
    assert parse_mileage("9 999 999 km") is None  # absurd, rejected
    assert parse_mileage(None) is None
    assert parse_mileage("aucun km") is None


def test_parse_brand_and_model():
    b, m = parse_brand_and_model("Renault Clio 4 dCi 90")
    assert b == "Renault"
    assert m and "Clio" in m

    b, m = parse_brand_and_model("Mercedes Classe C 220 2018 130000km")
    assert b == "Mercedes-Benz"
    assert m and "Classe" in m

    b, m = parse_brand_and_model("Land Rover Range Rover Evoque")
    assert b == "Land Rover"

    b, m = parse_brand_and_model("Dacia Duster 2017")
    assert b == "Dacia" and m and "Duster" in m

    # No brand match
    b, m = parse_brand_and_model("voiture économique")
    assert b is None and m is None


def test_parse_fuel():
    assert parse_fuel("Renault Clio Diesel") == FuelType.DIESEL
    assert parse_fuel("essence") == FuelType.GASOLINE
    assert parse_fuel("Toyota Prius hybride") == FuelType.HYBRID
    assert parse_fuel("Tesla électrique") == FuelType.ELECTRIC
    assert parse_fuel("Dacia GPL") == FuelType.LPG
    assert parse_fuel("dCi 90") == FuelType.DIESEL
    assert parse_fuel(None) is None
    assert parse_fuel("rouge") is None


def test_parse_transmission():
    assert parse_transmission("boîte automatique") == Transmission.AUTOMATIC
    assert parse_transmission("manuelle") == Transmission.MANUAL
    assert parse_transmission("DSG") == Transmission.AUTOMATIC
    assert parse_transmission("BVM 6") == Transmission.MANUAL
    assert parse_transmission(None) is None


def test_parse_body_type():
    assert parse_body_type("SUV 4x4") == BodyType.SUV
    assert parse_body_type("berline luxe") == BodyType.SEDAN
    assert parse_body_type("citadine") == BodyType.HATCHBACK
    assert parse_body_type("cabriolet") == BodyType.CONVERTIBLE
    assert parse_body_type("break SW") == BodyType.WAGON
    assert parse_body_type("pick up Hilux") == BodyType.PICKUP
    assert parse_body_type("monospace 7 places") == BodyType.VAN


def test_parse_condition():
    assert parse_condition("BMW accidenté") == Condition.DAMAGED
    assert parse_condition("voiture pour pièces") == Condition.DAMAGED
    assert parse_condition("non roulant") == Condition.DAMAGED
    assert parse_condition("voiture neuve") == Condition.NEW
    assert parse_condition("0 km") == Condition.NEW
    assert parse_condition("bon état") == Condition.USED
    assert parse_condition(None) == Condition.USED


def test_normalize_city():
    assert normalize_city("casablanca") == "Casablanca"
    assert normalize_city("Casa") == "Casablanca"
    assert normalize_city("fes") == "Fès"
    assert normalize_city("kenitra") == "Kénitra"
    assert normalize_city("el_jadida") == "El Jadida"
    assert normalize_city("El Jadida") == "El Jadida"
    assert normalize_city(None) is None
    # Unknown city falls through to title case
    assert normalize_city("zagora") == "Zagora"


def test_rental_filter():
    assert looks_like_rental_or_service("Voiture à louer Casablanca") is True
    assert looks_like_rental_or_service("Location voiture aéroport") is True
    assert looks_like_rental_or_service("rent a car") is True
    assert looks_like_rental_or_service("Renault Clio à vendre") is False
    assert looks_like_rental_or_service(None) is False


if __name__ == "__main__":
    import traceback
    failed = 0
    funcs = [obj for name, obj in list(globals().items())
             if name.startswith("test_") and callable(obj)]
    for fn in funcs:
        try:
            fn()
            print(f"  ok  {fn.__name__}")
        except Exception:
            failed += 1
            print(f"  FAIL  {fn.__name__}")
            traceback.print_exc()
    print(f"\n{len(funcs) - failed}/{len(funcs)} passed")
    sys.exit(1 if failed else 0)
