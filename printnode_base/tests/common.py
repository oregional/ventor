# Copyright 2021 VentorTech OU
# See LICENSE file for full copyright and licensing details.

import difflib
import inspect

from contextlib import contextmanager
from unittest.mock import patch
from odoo.service.model import get_public_method
from odoo.tests import common


SECURITY_GROUP = 'printnode_base.printnode_security_group_user'
BASE_INTERNAL_USER_GROUP = 'base.group_user'

# Devices from api.printnode
TEST_COMPUTERS_FROM_PRINTNODE = [
    {
        "hostname": "ventortech@VENTORTECH-DEV",
        "id": 413,
        "name": "VENTORTECH-DEV",
        "state": "disconnected",
    },
]
TEST_PRINTERS_FROM_PRINTNODE = [
    {
        "computer": TEST_COMPUTERS_FROM_PRINTNODE[0],
        "default": True,
        "description": "PDF",
        "id": 710,
        "name": "PDF",
        "state": 'online',
        "capabilities": {
            "bins": [
                "Auto",
                "Tray1",
                "Tray2"
            ],
        },
    },
]
TEST_SCALES_FROM_PRINTNODE = [
    {
        "computer": TEST_COMPUTERS_FROM_PRINTNODE[0],
        'productId': '730',
        'deviceName': 'Local Test Scales 2',
        'deviceNum': '2222',
    },
]


# Keep in sync with zpl_label_designer/tests/common.py, down to SPEC_KEYS
# (only here: self_readable and self_writeable in SPEC_KEYS)
# Printed as one block in the test log, so it can be copied from CI and sent to the Ventor PRO team
CONTRACT_BROKEN_MESSAGE = """
===== Ventor PRO API contract broken =====
Module: {module} {version}
Item: {item}
Problem: {problem}
{details}The Ventor PRO mobile app calls this directly. Keep it backward compatible,
or send this report to the Ventor PRO team and agree the change before release.
=========================================="""

# Keys a field spec may use. A misspelled key would silently skip its check, so it is rejected
SPEC_KEYS = {
    'type', 'comodel', 'related', 'required', 'selection_keys', 'self_readable', 'self_writeable',
}


class PrintNodeCommonMixin:
    """
    Setup and helpers shared by TestPrintNodeCommon and TestPrintNodeHttpCommon
    """

    def setUp(self):
        super(PrintNodeCommonMixin, self).setUp()

        self.company = self.env.ref('base.main_company')

        self.user = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Direct Print User',
            'company_id': self.company.id,
            'login': 'user_pn',
            # At least 8 characters: with auth_password_policy installed a shorter one is rejected
            'password': 'user_pn_password',
            'email': 'user@print.node',
            'groups_id': [(6, 0, [
                self.env.ref(SECURITY_GROUP).id,
                self.env.ref(BASE_INTERNAL_USER_GROUP).id,
            ])]
        })

        # Models
        self.so_model = self.env['ir.model'].search([('model', '=', 'sale.order')])

        # Reports
        self.so_report = self.env['ir.actions.report'].search([
            ('name', '=', 'Quotation / Order'),
            ('model', '=', 'sale.order'),
        ], limit=1)

        self.delivery_slip_report = self.env['ir.actions.report'].search([
            ('name', '=', 'Delivery Slip'),
        ], limit=1)

        self.report = self.env['ir.actions.report'].create({
            'name': 'Model Overview',
            'model': 'ir.model',
            'report_type': 'qweb-pdf',
            'report_name': 'base.report_irmodeloverview',
        })

        # PN account
        with patch.object(type(self.env['printnode.account']), '_send_printnode_request', return_value=[]):
            self.account = self.env['printnode.account'].create({
                'api_key': 'apikey',
            })
            self.account.flush_recordset(['status'])

        # Devices
        self.computer = self.env['printnode.computer'].create({
            'name': 'Local Computer',
            'status': 'connected',
            'account_id': self.account.id,
        })

        self.printer = self.env['printnode.printer'].create({
            'name': 'Local Printer',
            'status': 'offline',
            'computer_id': self.computer.id,
        })

        self.printer_bin = self.env['printnode.printer.bin'].create({
            'name': 'Test Bin',
            'printer_id': self.printer.id,
        })

        self.company_printer = self.env['printnode.printer'].create({
            'name': 'Company Printer',
            'status': 'online',
            'computer_id': self.computer.id,
        })

        self.user_printer = self.env['printnode.printer'].create({
            'name': 'User Printer',
            'status': 'online',
            'computer_id': self.computer.id,
        })

        self.action_printer = self.env['printnode.printer'].create({
            'name': 'Action Printer',
            'status': 'online',
            'computer_id': self.computer.id,
        })

        self.scales = self.env['printnode.scales'].create({
            'name': 'Local Scales',
            'device_num': 1,
            'printnode_id': 1,
            'status': 'offline',
            'computer_id': self.computer.id,
        })

        # Action methods
        printnode_action_method = self.env['printnode.action.method'].search([
            ('model_id', '=', self.so_model.id),
            ('method', '=', 'action_confirm'),
        ])

        self.action_method = (printnode_action_method if printnode_action_method else
                              self.env['printnode.action.method'].create({
                                  'name': 'SO Print',
                                  'model_id': self.so_model.id,
                                  'method': 'action_confirm',
                              }))

        self.action_button = self.env['printnode.action.button'].create({
            'model_id': self.so_model.id,
            'method_id': self.action_method.id,
            'description': 'Print SO by confirm button',
            'report_id': self.report.id,
            'printer_id': self.printer.id,
        })

        # Rules
        self.user_rule = self.env['printnode.rule'].create({
            'user_id': self.user.id,
            'printer_id': self.printer.id,
            'report_id': self.so_report.id,
        })

        # Scenarios
        self.scenario_action = self.env['printnode.scenario.action'].create({
            'name': "Test Direct Print Scenario Action",
            'code': 'test_scenario_action',
            'model_id': self.so_model.id,
            'reports_model_id': self.so_model.id,
        })

        self.scenario = self.env['printnode.scenario'].create({
            'action': self.scenario_action.id,
            'report_id': self.so_report.id,
        })

        # Partner
        self.partner = self.env['res.partner'].create({
            'name': 'Test Partner',
            'email': 'test.partner@example.com',
        })

        # Sale_order
        self.sale_order = self.env['sale.order'].create({
            'name': 'Test SO',
            'partner_id': self.partner.id,
            'printnode_printed': False,
        })

        # Delivery carrier
        self.delivery_carrier = self.env['delivery.carrier'].create({
            'name': 'Test Delivery Carrier',
            'product_id': self.env['product.product'].create({
                'name': 'Test Product',
                'type': 'product',
            }).id,
        })

        # Products
        self.product_id = self.env['product.product'].create({
            'name': 'Test Product',
            'type': 'product',
        })

        # Locations
        self.location_dest = self.env['stock.location'].create({
            'name': 'Test_dest_location',
            'usage': 'customer'
        })

        # Picking type
        self.picking_type_incoming = \
            self.env['stock.picking.type'].sudo().with_context(active_test=False).search([
                ('code', '=', 'incoming'),
            ], limit=1)

        # Stock picking
        self.stock_picking = self.env['stock.picking'].create({
            'location_id': self.env.ref('stock.stock_location_suppliers').id,
            'location_dest_id': self.location_dest.id,
            'move_type': 'direct',
            'picking_type_id': self.picking_type_incoming.id,
            'name': "Test Stock Picking",
        })

        # Stock move
        self.stock_move = self.env['stock.move'].create({
            'name': 'Test move',
            'product_id': self.product_id.id,
            'location_id': self.env.ref('stock.stock_location_suppliers').id,
            'location_dest_id': self.location_dest.id,
            'product_uom': self.env.ref('uom.product_uom_unit').id,
            'product_uom_qty': 2,
            'picking_type_id': self.picking_type_incoming.id,
            'picking_id': self.stock_picking.id,
        })

    # Keep in sync with zpl_label_designer/tests/common.py
    def _create_patch_object(self, target, attribute):
        """
        Improved object patcher method from
        'https://docs.python.org/3/library/unittest.mock-examples.html#nesting-patches'

        This method makes it easier to work with unittest.mock.patch()<.object()> functions.
        It avoids extra nested indentation as when using patch() with the "with" context manager.
        """

        patcher = patch.object(target, attribute)
        thing = patcher.start()
        self.addCleanup(patcher.stop)
        return thing

    def _create_workstation(self):
        """
        Create a test workstation and define printers and scales.
        """
        workstation_id = self.env['printnode.workstation'].create({
            'name': 'Test Workstation',
            'printer_id': self.printer.id,
            'label_printer_id': self.label_printer.id,
            'scales_id': self.scales.id,
        })

        return workstation_id

    # Keep in sync with zpl_label_designer/tests/common.py, from here to the end of the class
    # (only here: the self_readable/self_writeable checks in _assert_field_contract,
    # and _assert_methods_contract with _assert_method_contract)
    def _contract_message(self, item, problem, details=()):
        """
        Failure message of the Ventor PRO API contract tests.

        A block headed "Ventor PRO API contract broken", so a red pipeline says at once that the
        change may break the mobile app. It names the module and its version, what broke and,
        in `details`, what the item looks like now: the report is ready to send to the team.
        """
        module = self.env['ir.module.module']._get(self.test_module)
        return CONTRACT_BROKEN_MESSAGE.format(
            module=self.test_module,
            version=module.installed_version,
            item=item,
            problem=problem,
            details=''.join(f'{line}\n' for line in details),
        )

    def _similar_names(self, name, candidates):
        """
        Names close to `name`, to hint at what a renamed item is called now.

        Only a hint: a similar name may be another, older item.
        """
        similar = difflib.get_close_matches(name, list(candidates), n=5, cutoff=0.6)
        return ', '.join(similar) or 'none'

    @contextmanager
    def _assert_contract(self, item):
        """
        Turn an error raised by a call the app makes into a contract failure.

        Without it such an error shows up as a bare traceback that does not mention the app.
        The original error is kept in the message.
        """
        try:
            # A database error aborts the transaction, and the report could not read the module version
            with self.env.cr.savepoint():
                yield
        except AssertionError:
            raise
        except Exception as exc:
            self.fail(self._contract_message(item, f'{type(exc).__name__}: {exc}'))

    def _assert_contract_equal(self, actual, expected, item, problem):
        """
        assertEqual for values the app reads, with the expected and the actual value in the report
        """
        if actual != expected:
            self.fail(self._contract_message(item, problem, [
                f'Expected: {expected!r}',
                f'Now: {actual!r}',
            ]))

    def _assert_fields_contract(self, contract):
        """
        Check every field of a {model: {field: spec}} contract.

        Supported spec keys are in SPEC_KEYS, an unknown key raises ValueError.
        Each field is checked in its own subTest, so one run reports every broken field.
        """
        for model_name, fields_spec in contract.items():
            for field_name, spec in fields_spec.items():
                with self.subTest(field=f'{model_name}.{field_name}'):
                    self._assert_field_contract(model_name, field_name, spec)

    def _assert_field_contract(self, model_name, field_name, spec):
        item = f'{model_name}.{field_name}'

        unknown = set(spec) - SPEC_KEYS
        if unknown:
            raise ValueError(f'{item}: unknown contract spec keys {sorted(unknown)}')

        if model_name not in self.env:
            self.fail(self._contract_message(item, 'the model does not exist', [
                f'Similar models now: {self._similar_names(model_name, self.env.registry)}',
            ]))

        model = self.env[model_name]
        field = model._fields.get(field_name)
        if field is None:
            self.fail(self._contract_message(item, 'the field does not exist', [
                f'Similar fields now on {model_name}: {self._similar_names(field_name, model._fields)}',
            ]))

        changes = []
        if field.type != spec['type']:
            changes.append(f"Type: expected {spec['type']!r}, now {field.type!r}")
        if 'comodel' in spec and field.comodel_name != spec['comodel']:
            changes.append(f"Comodel: expected {spec['comodel']!r}, now {field.comodel_name!r}")
        if 'related' in spec and field.related != spec['related']:
            changes.append(f"Related: expected {spec['related']!r}, now {field.related!r}")
        if spec.get('required') and not field.required:
            changes.append('Required: expected True, now False')
        if 'selection_keys' in spec and field.type == 'selection':
            values = field.get_values(self.env)
            missing = [key for key in spec['selection_keys'] if key not in values]
            if missing:
                changes.append(f'Selection values missing: {", ".join(missing)}')
                changes.append(f'Selection values now: {", ".join(values)}')
        # Users read and write these fields on their own record without admin rights
        if spec.get('self_readable') and field_name not in model.SELF_READABLE_FIELDS:
            changes.append('Readable by the user on their own record: expected True, now False')
        if spec.get('self_writeable') and field_name not in model.SELF_WRITEABLE_FIELDS:
            changes.append('Writeable by the user on their own record: expected True, now False')

        if changes:
            self.fail(self._contract_message(item, 'the field changed', changes))

    def _assert_methods_contract(self, contract):
        """
        Check every method of a {model: {method: [arguments the app passes, in order]}} contract.

        A method must stay callable over RPC and accept the app's arguments.
        Each method is checked in its own subTest, so one run reports every broken method.
        """
        for model_name, methods_spec in contract.items():
            for method_name, arguments in methods_spec.items():
                with self.subTest(method=f'{model_name}.{method_name}'):
                    self._assert_method_contract(model_name, method_name, arguments)

    def _assert_method_contract(self, model_name, method_name, arguments):
        item = f'{model_name}.{method_name}'

        if model_name not in self.env:
            self.fail(self._contract_message(item, 'the model does not exist', [
                f'Similar models now: {self._similar_names(model_name, self.env.registry)}',
            ]))

        model = self.env[model_name]
        model_class = type(model)
        public_methods = [
            name for name in dir(model_class)
            if not name.startswith('_') and callable(getattr(model_class, name, None))
        ]

        # The same check Odoo runs before an RPC call
        try:
            method = get_public_method(model, method_name)
        except AttributeError:
            self.fail(self._contract_message(item, 'the method does not exist', [
                f'Similar methods now on {model_name}: {self._similar_names(method_name, public_methods)}',
            ]))
        except Exception as exc:
            self.fail(self._contract_message(item, 'the method cannot be called over RPC any more', [
                f'Error now: {type(exc).__name__}: {exc}',
            ]))

        signature = inspect.signature(method)
        try:
            signature.bind(model, *arguments)
        except TypeError as exc:
            self.fail(self._contract_message(item, "the method does not accept the app's arguments", [
                f'Arguments the app passes: {arguments}',
                f'Signature now: {method_name}{signature}',
                f'Error now: {exc}',
            ]))


class TestPrintNodeCommon(PrintNodeCommonMixin, common.TransactionCase):
    """
    Setup to be used post-install with printnode_base test configuration
    """


class TestPrintNodeHttpCommon(PrintNodeCommonMixin, common.HttpCase):
    """
    Same setup as TestPrintNodeCommon, for tests that call routes over HTTP
    """
