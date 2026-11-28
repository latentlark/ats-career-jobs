"""Country is filled from location text when the ATS does not send a country field."""
from src.country import fill_country, infer_country


def test_gitlab_style_locations():
    assert infer_country('Bangalore, India') == 'IN'
    assert infer_country('Remote, Canada; Remote, United States') == 'CA; US'
    assert infer_country('Remote, United Kingdom') == 'GB'
    assert infer_country('Remote') is None


def test_us_city_state_is_not_canada():
    assert infer_country('San Francisco, CA') == 'US'
    assert infer_country('New York, NY') == 'US'
    assert infer_country('Austin, Texas') == 'US'


def test_personio_cities_and_n26():
    assert infer_country('München') == 'DE'
    assert infer_country('Köln') == 'DE'
    assert infer_country('Berlin') == 'DE'
    assert infer_country('Madrid') == 'ES'


def test_or_and_us_prefix():
    assert infer_country('Poland OR Romania') == 'PL; RO'
    assert infer_country('US-NYC') == 'US'
    assert infer_country('Sweden (Remote)') == 'SE'


def test_fill_country_leaves_existing_value():
    row = {'country': 'US', 'location': 'London, UK'}
    assert fill_country(row)['country'] == 'US'
    row = {'country': None, 'location': 'London, UK', 'locations': []}
    assert fill_country(row)['country'] == 'GB'
