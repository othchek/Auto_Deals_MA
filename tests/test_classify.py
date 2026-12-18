from autodeals.classify import hidden_reason
from autodeals.models import RawCar


def _car(title, description=None):
    return RawCar(source="avito", source_id="1", city_slug="rabat", url="https://x", title=title,
                  description=description)


def test_rental_and_chauffeur_ads_are_hidden_as_rental():
    assert hidden_reason(_car("Location voiture Casablanca pas cher")) == "rental"
    assert hidden_reason(_car("Voiture à louer avec chauffeur")) == "rental"


def test_damaged_cars_are_hidden_as_damaged():
    assert hidden_reason(_car("Golf 6 2012", "vendue pour pièces, moteur HS")) == "damaged"
    assert hidden_reason(_car("Clio accidentée")) == "damaged"


def test_normal_sale_is_visible():
    assert hidden_reason(_car("Dacia Logan 2016 diesel", "Très propre, première main")) is None


def test_motorcycles_and_trucks_are_hidden_as_not_a_car():
    for title in (
        "Yamaha r7 Conteur TFt replace",       # real Facebook ad, Dec 2026
        "Express frigo model 2022 casa négatif",  # real Facebook ad: refrigerated utility van
        "Moto Kawasaki Z900 2021",
        "Scooter Vespa Primavera",
        "Yamaha TMAX 560",
        "Quad 450 cc",
        "Camion Isuzu NPR 2015",
        "Tracteur agricole Massey Ferguson",
        "Remorque 2 essieux",
        "دراجة نارية",
        "Sym sanphony S",                      # real Facebook ads, Dec 2026 (second look)
        "Triporteur model 26 chhar 8 darb 3000 km",
        "Massey Ferguson 275",
    ):
        assert hidden_reason(_car(title)) == "not_a_car", title


def test_family_vans_and_normal_cars_stay_visible():
    for title in ("Dacia Dokker 2020 diesel", "Renault Kangoo 1.5 dci", "Hyundai Staria 9 places",
                  "Peugeot 208 GT line", "Mercedes Vito 2019", "Motor jdid Clio 4"):
        assert hidden_reason(_car(title)) is None, title
