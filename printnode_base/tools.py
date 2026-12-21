# Copyright 2021 VentorTech OU
# See LICENSE file for full copyright and licensing details.

import json

from odoo import fields

# requests raises simplejson.JSONDecodeError when simplejson is installed,
# newer Odoo 17 re-raises it as json.JSONDecodeError (odoo/tools/_monkeypatches.py)
try:
    from simplejson import JSONDecodeError as SimpleJSONDecodeError
except ImportError:
    SimpleJSONDecodeError = json.JSONDecodeError

JSON_DECODE_ERRORS = (json.JSONDecodeError, SimpleJSONDecodeError)


def convert_iso_to_date(value):
    """
    Convert ISO date/datetime string to Odoo Date value.
    """
    if not value:
        return False

    return fields.Date.to_date(value)
