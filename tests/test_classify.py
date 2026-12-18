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
