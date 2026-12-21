# Copyright 2026 VentorTech OU
# See LICENSE file for full copyright and licensing details.

import base64
import json

from odoo import http
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import TestPrintNodeCommon, TestPrintNodeHttpCommon


FIELDS = {
    # Users set their printers from the app, on their own record and without admin rights
    'res.users': {
        'printnode_enabled': {'type': 'boolean', 'self_readable': True, 'self_writeable': True},
        'printnode_printer': {
            'type': 'many2one',
            'comodel': 'printnode.printer',
            'self_readable': True,
            'self_writeable': True,
        },
        'user_label_printer': {
            'type': 'many2one',
            'comodel': 'printnode.printer',
            'self_readable': True,
            'self_writeable': True,
        },
    },
    # The app lists workstations and shows their default printer
    'printnode.workstation': {
        'name': {'type': 'char', 'required': True},
        'printer_id': {'type': 'many2one', 'comodel': 'printnode.printer'},
    },
    # The app prints attachments through this wizard
    'printnode.attach.universal.wizard': {
        'attach_line_ids': {'type': 'one2many', 'comodel': 'printnode.attach.line'},
        'printer_id': {'type': 'many2one', 'comodel': 'printnode.printer'},
        'with_custom_qty': {'type': 'boolean'},
    },
    'printnode.attach.line': {
        'name': {'type': 'char'},
        'mimetype': {'type': 'char'},
        'attachment_id': {'type': 'many2one', 'comodel': 'ir.attachment'},
        'quantity': {'type': 'integer'},
    },
    # The app prints product labels through this wizard
    'product.label.layout': {
        'is_dpc_enabled': {'type': 'boolean'},
        'printer_id': {'type': 'many2one', 'comodel': 'printnode.printer'},
        'product_line_ids': {'type': 'one2many', 'comodel': 'product.label.layout.line'},
        'product_tmpl_line_ids': {'type': 'one2many', 'comodel': 'product.label.layout.line'},
    },
    'product.label.layout.line': {
        'product_id': {'type': 'many2one', 'comodel': 'product.product'},
        'product_tmpl_id': {'type': 'many2one', 'comodel': 'product.template'},
        'quantity': {'type': 'integer'},
    },
    # The app reads the company label format and sends it back as-is as the label wizard print_format,
    # so every format a company may have set has to stay
    'res.company': {
        'print_labels_format': {
            'type': 'selection',
            'selection_keys': ['dymo', '2x7xprice', '4x7xprice', '4x12', '4x12xprice', 'zpl', 'zplxprice'],
        },
    },
}

METHODS = {
    # model: {method: arguments the app passes, in order}
    'printnode.attach.universal.wizard': {'do_print': []},
    'product.label.layout': {'process': []},
    'stock.picking': {'print_last_shipping_labels': []},
}


@tagged('post_install', '-at_install', 'pn_ventor_api')  # can be run by test-tag
class TestVentorApiContract(TestPrintNodeCommon):
    """
    Tests of the Ventor PRO API contract: fields, methods and context keys the mobile app uses
    directly.

    The app is released through app stores, so a rename here breaks installed apps before they
    can be updated. A failing test means the change needs the Ventor PRO team's agreement,
    not only a fix of the test.
    """

    def setUp(self):
        super(TestVentorApiContract, self).setUp()

        # Needed by _create_workstation()
        self.label_printer = self.env['printnode.printer'].create({
            'name': 'Local Label Printer',
            'status': 'online',
            'computer_id': self.computer.id,
        })

    def test_fields(self):
        """
        Test that the fields the app reads and writes keep their name, type and access
        """
        self._assert_fields_contract(FIELDS)

    def test_methods(self):
        """
        Test that the methods the app calls stay callable over RPC with the app's arguments
        """
        self._assert_methods_contract(METHODS)

    def test_user_sets_own_printers(self):
        """
        Test that a user without admin rights reads and writes their own printer settings
        """
        user = self.user.with_user(self.user)

        with self._assert_contract('res.users.write'):
            user.write({
                'printnode_enabled': True,
                'printnode_printer': self.user_printer.id,
                'user_label_printer': self.printer.id,
            })
        with self._assert_contract('res.users.read'):
            values = user.read(['printnode_enabled', 'printnode_printer', 'user_label_printer'])[0]

        problem = 'a user does not get back the printer settings they saved'
        self._assert_contract_equal(values['printnode_enabled'], True, 'res.users.printnode_enabled', problem)
        self._assert_contract_equal(
            values['printnode_printer'][0], self.user_printer.id, 'res.users.printnode_printer', problem)
        self._assert_contract_equal(
            values['user_label_printer'][0], self.printer.id, 'res.users.user_label_printer', problem)

    def test_attach_wizard_prints_attachments(self):
        """
        Test that the attachment wizard opened with the app's context lists the attachments,
        preselects the workstation printer and reports success
        """
        workstation = self._create_workstation()
        # Fallback printer: if the workstation key is ignored, the wizard is still created
        # and the test reports the key, not a missing printer
        self.company.printnode_printer = self.company_printer
        attachment = self.env['ir.attachment'].create({
            'name': 'Test_attachment.pdf',
            'datas': base64.b64encode(b'%PDF-1.4 test'),
            'mimetype': 'application/pdf',
            'res_model': 'sale.order',
            'res_id': self.sale_order.id,
        })

        # The app sends printnode_workstation_id on every call when a workstation is selected
        Wizard = self.env['printnode.attach.universal.wizard'].with_context(
            active_model='sale.order',
            active_id=self.sale_order.id,
            active_ids=self.sale_order.ids,
            printnode_workstation_id=workstation.id,
        )
        with self._assert_contract('printnode.attach.universal.wizard.create'):
            wizard = Wizard.create({})

        self._assert_contract_equal(
            wizard.attach_line_ids.attachment_id.ids, attachment.ids,
            'printnode.attach.universal.wizard.attach_line_ids', 'the attachments of the record are not listed')
        self._assert_contract_equal(
            wizard.printer_id, workstation.printer_id,
            'context key printnode_workstation_id', 'the printer of the workstation is not preselected')

        self._create_patch_object(type(self.printer), 'printnode_print_b64')

        with self._assert_contract('printnode.attach.universal.wizard.do_print'):
            action = wizard.do_print()

        item = 'printnode.attach.universal.wizard.do_print'
        self._assert_contract_equal(
            action.get('tag'), 'display_notification', item, 'the result is not a notification')
        self._assert_contract_equal(
            action.get('params', {}).get('type'), 'success', item, 'the notification is not a success')
        self._assert_contract_equal(
            bool(action.get('params', {}).get('message')), True, item, 'the notification has no message')

    def test_label_wizard_process_passes_printer(self):
        """
        Test that the label wizard created with the app's context fills the product lines,
        and that process() returns the printer and the source document in the action context
        """
        self.company.printnode_enabled = True
        self.user.printnode_enabled = True

        Wizard = self.env['product.label.layout'].with_user(self.user).with_context(
            default_product_ids=self.product_id.ids)
        with self._assert_contract('product.label.layout.create'):
            wizard = Wizard.create({
                'print_format': 'dymo',
                'printer_id': self.printer.id,
            })

        self._assert_contract_equal(
            wizard.product_line_ids.product_id, self.product_id,
            'product.label.layout.product_line_ids', 'default_product_ids no longer fills the product lines')

        with self._assert_contract('product.label.layout.process'):
            action = wizard.process()

        context = action.get('context', {})
        item = 'product.label.layout.process'
        self._assert_contract_equal(
            context.get('printer_id'), self.printer.id, item, 'the action context has no printer_id')
        self._assert_contract_equal(
            bool(context.get('source_document')), True, item, 'the action context has no source_document')


@tagged('post_install', '-at_install', 'pn_ventor_api')  # can be run by test-tag
class TestVentorApiContractReportRoutes(TestPrintNodeHttpCommon):
    """
    Tests of the Ventor PRO API contract: /report/check and /report/print
    """

    def setUp(self):
        super(TestVentorApiContractReportRoutes, self).setUp()

        self.company.printnode_enabled = True
        self.user.printnode_enabled = True

        # A text report does not need wkhtmltopdf
        view = self.env['ir.ui.view'].create({
            'type': 'qweb',
            'name': 'printnode_base.test_partner_text_report',
            'key': 'printnode_base.test_partner_text_report',
            'arch': '<t><t t-foreach="docs" t-as="doc">Partner <t t-out="doc.name"/></t></t>',
        })
        self.text_report = self.env['ir.actions.report'].create({
            'name': 'Test Partner Text Report',
            'model': 'res.partner',
            'report_type': 'qweb-text',
            'report_name': view.key,
            'report_file': view.key,
        })

    def _post_report(self, route, request_values):
        """
        Post a report request the way the app does
        """
        self.authenticate(self.user.login, 'user_pn_password')

        return self.url_open(route, data={
            'data': json.dumps(request_values),
            'context': json.dumps({}),
            'token': 'dummy-because-api-expects-one',
            'csrf_token': http.Request.csrf_token(self),
        })

    def _report_request(self):
        """
        The five values the app sends: report url, report type, printer, printer bin, source document
        """
        url = f'/report/text/{self.text_report.report_name}/{self.partner.id}'
        return [url, 'qweb-text', self.user_printer.id, False, 'Ventor PRO']

    def _assert_response_ok(self, response, item, problem):
        """
        Check that the route answered 200, with the answer in the report when it did not.

        odoo.http is muted in these tests, so the server error is only in the answer.
        """
        if response.status_code != 200:
            self.fail(self._contract_message(item, problem, [
                'Expected: 200',
                f'Now: {response.status_code}',
                f'Answer now: {response.text[:500]}',
            ]))

    # The app sends a token that these routes do not take: Odoo drops it with a warning
    @mute_logger('odoo.http')
    def test_report_check(self):
        """
        Test that /report/check answers exactly "true" to the app's five-value request
        """
        response = self._post_report('/report/check', self._report_request())

        problem = 'the answer to a printable report is not exactly "true"'
        self._assert_response_ok(response, '/report/check', problem)
        self._assert_contract_equal(response.text, 'true', '/report/check', problem)

    @mute_logger('odoo.http')
    def test_report_print(self):
        """
        Test that /report/print sends the report and answers with success and a message
        """
        print_b64 = self._create_patch_object(type(self.printer), 'printnode_print_b64')
        print_b64.return_value = True

        response = self._post_report('/report/print', self._report_request())

        item = '/report/print'
        self._assert_response_ok(response, item, 'the request failed')
        with self._assert_contract(item):
            answer = json.loads(response.text)

        self._assert_contract_equal(answer.get('success'), True, item, 'the answer is not a success')
        self._assert_contract_equal(bool(answer.get('message')), True, item, 'the answer has no message')
        self._assert_contract_equal(print_b64.call_count, 1, item, 'the report was not sent to the printer')
