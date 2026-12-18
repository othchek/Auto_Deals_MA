"""Pure-function tests for autodeals.parsing: text -> typed values."""
from autodeals.parsing import (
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
    assert parse_fuel("Renault Clio Diesel") == "diesel"
    assert parse_fuel("essence") == "gasoline"
    assert parse_fuel("Toyota Prius hybride") == "hybrid"
    assert parse_fuel("Tesla électrique") == "electric"
    assert parse_fuel("Dacia GPL") == "lpg"
    assert parse_fuel("dCi 90") == "diesel"
    assert parse_fuel(None) is None
    assert parse_fuel("rouge") is None


def test_parse_transmission():
    assert parse_transmission("boîte automatique") == "automatic"
    assert parse_transmission("manuelle") == "manual"
    assert parse_transmission("DSG") == "automatic"
    assert parse_transmission("BVM 6") == "manual"
    assert parse_transmission(None) is None


def test_parse_body_type():
    assert parse_body_type("SUV 4x4") == "suv"
    assert parse_body_type("berline luxe") == "sedan"
    assert parse_body_type("citadine") == "hatchback"
    assert parse_body_type("cabriolet") == "convertible"
    assert parse_body_type("break SW") == "wagon"
    assert parse_body_type("pick up Hilux") == "pickup"
    assert parse_body_type("monospace 7 places") == "van"


def test_parse_condition():
    assert parse_condition("BMW accidenté") == "damaged"
    assert parse_condition("voiture pour pièces") == "damaged"
    assert parse_condition("non roulant") == "damaged"
    assert parse_condition("voiture neuve") == "new"
    assert parse_condition("0 km") == "new"
    assert parse_condition("bon état") == "used"
    assert parse_condition(None) == "used"


def test_parse_condition_ignores_denied_damage():
    # Real Avito wording: sellers saying the car was NEVER damaged.
    for text in (
        "Clio 4 jamais accidentée, peinture originale",
        "Reprise de votre ancien véhicule (sous réserve qu'il n'ait jamais été accidenté).",
        "expertisée et ne présente pas d'accident ni de blocage administratif",
        "Expertisé sur 150 points de contrôle : ni accident, ni blocage administratif",
        "ne fait objet d’aucun accident ou opposition",
        "✅ Aucun accident",
        "voiture sans accident",
        "non accidentée",
    ):
        assert parse_condition(text) == "used", text
    # A denial elsewhere doesn't cancel a real one.
    text = "jamais accidentée avant. Maintenant accidentée à l'avant, pour pièces"
    assert parse_condition(text) == "damaged"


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



def test_parse_condition_mileage_ending_in_zero_is_not_new():
    assert parse_condition("Audi Q3 2019, 150 000 km") == "used"
    assert parse_condition("Kia Picanto 0km") == "new"


def test_parse_mileage_in_running_text():
    assert parse_mileage("model 2013, 180 000 km, mazot") == 180000
    assert parse_mileage("Clio 4 2017 - 95.000 km - diesel") == 95000
    assert parse_mileage("année 2019 kilométrage 120000km") == 120000
