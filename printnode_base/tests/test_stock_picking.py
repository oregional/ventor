# Copyright 2021 VentorTech OU
# See LICENSE file for full copyright and licensing details.

import base64
from datetime import timedelta
from unittest.mock import patch, call

from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tools import SQL

from .common import TestPrintNodeCommon


TRACKING_NUMBER = 'TRK0001'
RETURN_TRACKING_NUMBER = 'RET0001'
LABEL_CONTENT = b'Test label content'


@tagged('post_install', '-at_install', 'pn_stock_piking')  # can be run by test-tag
class TestPrintNodeStockPicking(TestPrintNodeCommon):
    """
    Tests of StockPicking model methods
    """

    def setUp(self):
        super(TestPrintNodeStockPicking, self).setUp()

        self.package = self.env['stock.package'].create({
            'name': 'Test package',
        })

        self.product = self.env['product.product'].create({
            'name': 'Test product',
            'is_storable': True,
        })

        self.source_location = self.env['stock.location'].create({
            'name': 'Source location',
            'usage': 'internal',
        })

        self.destination_location = self.env['stock.location'].create({
            'name': 'Destination location',
            'usage': 'internal',
        })

        self.test_stock_picking = self.env['stock.picking'].create({
            'location_id': self.env.ref('stock.stock_location_suppliers').id,
            'location_dest_id': self.location_dest.id,
            'move_type': 'direct',
            'picking_type_id': self.picking_type_incoming.id,
            'move_line_ids': [(0, 0, {
                'product_id': self.product.id,
                'quantity': 1,
                'location_id': self.source_location.id,
                'location_dest_id': self.destination_location.id,
            })]
        })

        self.delivery_carrier.printer_id = self.printer

        # Shipping label settings of the company come from the database, the tests expect the defaults
        self.company.write({
            'print_package_with_label': False,
            'print_sl_by_keyword': False,
            'print_sl_from_attachment': False,
        })

        self.out_stock_picking = self.env['stock.picking'].create({
            'location_id': self.source_location.id,
            'location_dest_id': self.location_dest.id,
            'move_type': 'direct',
            'picking_type_id': self.env.ref('stock.picking_type_out').id,
            'carrier_id': self.delivery_carrier.id,
            'move_line_ids': [(0, 0, {
                'product_id': self.product.id,
                'quantity': 1,
                'location_id': self.source_location.id,
                'location_dest_id': self.location_dest.id,
            })]
        })

    def test_scenario_print_package_on_put_in_pack(self):
        """
        Test _scenario_print_package_on_put_in_pack method
        """

        test_objects_for_print = self.env[self.scenario.model_id.model].search([])

        with self.cr.savepoint(), patch.object(
            type(self.env['printnode.printer']),
            'printnode_print',
        ) as mock_printnode_printer:
            self.env['stock.picking']._scenario_print_package_on_put_in_pack(
                report_id=self.so_report,
                printer_id=self.printer,
                number_of_copies=1,
                packages_to_print=test_objects_for_print
            )
            mock_printnode_printer.assert_called_once_with(
                self.so_report,
                test_objects_for_print,
                copies=1,
                options={},
                data={'source_document': []},
            )

    def test_scenario_print_document_on_picking_status_change(self):
        """
        Test _scenario_print_document_on_picking_status_change method
        """

        stock_picking = self.env['stock.picking'].search([], limit=1)

        with self.cr.savepoint(), patch.object(
                type(self.env['printnode.printer']),
                'printnode_print',
        ) as mock_printnode_printer:
            stock_picking._scenario_print_document_on_picking_status_change(
                report_id=self.so_report,
                printer_id=self.printer,
                number_of_copies=1,
                packages_to_print=stock_picking
            )
            mock_printnode_printer.assert_called_once_with(
                self.so_report,
                stock_picking,
                copies=1,
                options={},
                data={'source_document': stock_picking.mapped('name')},
            )

    def test_scenario_print_packages_label_on_transfer(self):
        """
        Test _scenario_print_packages_label_on_transfer method
        """

        history = self.env['stock.package.history'].create({
            'company_id': self.test_stock_picking.company_id.id,
            'package_id': self.package.id,
            'package_name': self.package.name,
            'move_line_ids': [(6, 0, self.test_stock_picking.move_line_ids.ids)],
            'picking_ids': [(4, self.test_stock_picking.id)],
        })

        self.test_stock_picking.package_history_ids = [(4, history.id)]

        with self.cr.savepoint(), patch.object(
                type(self.env['printnode.printer']),
                'printnode_print',
        ) as mock_printnode_printer:
            self.test_stock_picking._scenario_print_packages_label_on_transfer(
                report_id=self.so_report,
                printer_id=self.printer,
                number_of_copies=1,
            )
            mock_printnode_printer.assert_called_once_with(
                self.so_report,
                self.package,
                copies=1,
                options={},
                data={'source_document': self.test_stock_picking.mapped('name')},
            )

    def test_get_return_label_attachments(self):
        """
        Test _get_return_label_attachments method
        """

        picking = self.out_stock_picking
        return_label_prefix = self.delivery_carrier.get_return_label_prefix()
        label_message = self._post_shipping_label_message(picking, [f'LabelShipping-{TRACKING_NUMBER}.pdf'])
        return_label_message = self._post_return_label_message(picking)

        # Expected no return labels in the message without return label attachments
        self.assertEqual(picking._get_return_label_attachments(label_message, return_label_prefix), [])

        # Expected attachments of the return label message to be return labels
        self.assertEqual(
            picking._get_return_label_attachments(return_label_message, return_label_prefix),
            [(0, 0, {'document_id': return_label_message.attachment_ids.id, 'is_return_label': True})],
        )

    def test_print_last_shipping_labels(self):
        """
        Test print_last_shipping_labels method
        """

        picking = self.out_stock_picking

        with self.cr.savepoint(), patch.object(
                type(picking),
                'print_last_shipping_labels_from_attachments',
        ) as mock_print_from_attachments:
            # Expected nothing to happen for a picking that is not a delivery
            self.assertIsNone(self.test_stock_picking.print_last_shipping_labels())
            mock_print_from_attachments.assert_not_called()

            # No shipping labels. Expected printing of the last attachments
            picking.print_last_shipping_labels()
            mock_print_from_attachments.assert_called_once_with(raise_exception=True)

        old_label = self._create_shipping_label(picking, 'LabelShipping-1.pdf')
        last_label_1 = self._create_shipping_label(picking, 'LabelShipping-2.pdf')
        last_label_2 = self._create_shipping_label(picking, 'LabelShipping-3.pdf')
        self._create_shipping_label(picking, 'LabelShipping-4.pdf', label_status='inactive')
        self._update_create_date(old_label, self.env.cr.now() - timedelta(minutes=10))

        with self.cr.savepoint(), patch.object(type(self.printer), 'printnode_print_b64') \
                as mock_printnode_print_b64:
            picking.print_last_shipping_labels()

            # Expected active labels created within 5 minutes before the last label to be printed.
            # The labels share create_date, so the order of printing is not defined
            self.assertCountEqual(
                mock_printnode_print_b64.call_args_list,
                [self._get_label_print_call(label) for label in last_label_1 | last_label_2],
            )

    def test_print_shipping_labels(self):
        """
        Test print_shipping_labels method
        """

        active_label = self._create_shipping_label(self.out_stock_picking, 'LabelShipping-1.pdf')
        inactive_label = self._create_shipping_label(
            self.out_stock_picking,
            'LabelShipping-2.pdf',
            label_status='inactive',
        )
        self._create_shipping_label(self.test_stock_picking, 'LabelShipping-3.pdf')

        with self.cr.savepoint(), patch.object(type(self.printer), 'printnode_print_b64') \
                as mock_printnode_print_b64:
            # Expected nothing to be printed for a picking that is not a delivery
            self.test_stock_picking.print_shipping_labels()
            mock_printnode_print_b64.assert_not_called()

            # Expected all labels of the delivery to be printed, inactive ones too
            self.out_stock_picking.print_shipping_labels()
            self.assertCountEqual(
                mock_printnode_print_b64.call_args_list,
                [self._get_label_print_call(label) for label in active_label | inactive_label],
            )

    def test_print_last_shipping_labels_from_attachments(self):
        """
        Test print_last_shipping_labels_from_attachments method
        """

        picking = self.out_stock_picking

        with self.cr.savepoint(), patch.object(type(self.printer), 'printnode_print_b64') \
                as mock_printnode_print_b64:
            # Expected nothing to happen for a picking that is not a delivery
            self._create_label_attachment(self.test_stock_picking, 'LabelShipping-1.pdf')
            self.assertIsNone(
                self.test_stock_picking.print_last_shipping_labels_from_attachments(raise_exception=True)
            )

            # No attachments. Expected UserError only with raise_exception
            self.assertIsNone(picking.print_last_shipping_labels_from_attachments())
            with self.assertRaises(UserError):
                picking.print_last_shipping_labels_from_attachments(raise_exception=True)

            mock_printnode_print_b64.assert_not_called()

        old_attachment = self._create_label_attachment(picking, 'LabelShipping-2.pdf')
        pdf_attachment = self._create_label_attachment(picking, 'LabelShipping-3.pdf')
        zpl_attachment = self._create_label_attachment(picking, 'LabelShipping-4.zpl')
        self._update_create_date(old_attachment, self.env.cr.now() - timedelta(minutes=10))

        with self.cr.savepoint(), patch.object(type(self.printer), 'printnode_print_b64') \
                as mock_printnode_print_b64:
            picking.print_last_shipping_labels_from_attachments()

            # Expected attachments created within 5 minutes before the last one to be printed
            self.assertCountEqual(
                mock_printnode_print_b64.call_args_list,
                [
                    self._get_attachment_print_call(pdf_attachment, 'qweb-pdf'),
                    self._get_attachment_print_call(zpl_attachment, 'qweb-text'),
                ],
            )

    def test_send_to_shipper(self):
        """
        Test send_to_shipper method: the shipping label is created and printed
        """

        picking = self.out_stock_picking
        self._enable_shipping_label_auto_print()
        mock_send_shipping = self._patch_send_shipping()

        with self.cr.savepoint(), patch.object(type(self.printer), 'printnode_print_b64') \
                as mock_printnode_print_b64:
            picking.send_to_shipper()

            mock_send_shipping.assert_called_once_with(picking)

            shipping_label = picking.shipping_label_ids
            self.assertEqual(len(shipping_label), 1)
            self.assertEqual(shipping_label.tracking_numbers, TRACKING_NUMBER)
            self.assertEqual(
                mock_printnode_print_b64.call_args_list,
                [self._get_label_print_call(shipping_label)],
            )

    def test_send_to_shipper_without_auto_print(self):
        """
        Test send_to_shipper method: shipping labels are created, but not printed
        while automatic printing is disabled
        """

        picking = self.out_stock_picking
        self._enable_shipping_label_auto_print()
        self._patch_send_shipping()

        with self.cr.savepoint(), patch.object(type(self.printer), 'printnode_print_b64') \
                as mock_printnode_print_b64:
            # Automatic printing of shipping labels is disabled for the company
            self.company.auto_send_slp = False
            picking.send_to_shipper()

            # Direct Print is disabled for the company
            self.company.write({
                'auto_send_slp': True,
                'printnode_enabled': False,
            })
            picking.send_to_shipper()

            # Direct Print is disabled for the current user
            self.company.printnode_enabled = True
            self.env.user.printnode_enabled = False
            picking.send_to_shipper()

            self.assertTrue(picking.shipping_label_ids)
            mock_printnode_print_b64.assert_not_called()

    def test_send_to_shipper_without_tracking_number(self):
        """
        Test send_to_shipper method: nothing is created or printed
        when the carrier returns no tracking number
        """

        picking = self.out_stock_picking
        self._enable_shipping_label_auto_print()
        self.company.print_sl_from_attachment = True
        self._create_label_attachment(picking, 'LabelShipping-1.pdf')

        with self.cr.savepoint(), patch.object(type(self.printer), 'printnode_print_b64') \
                as mock_printnode_print_b64:
            # The carrier with fixed price returns no tracking number
            picking.send_to_shipper()

            self.assertFalse(picking.carrier_tracking_ref)
            self.assertFalse(picking.shipping_label_ids)
            mock_printnode_print_b64.assert_not_called()

    def test_send_to_shipper_without_printer(self):
        """
        Test send_to_shipper method: UserError is raised before sending the shipment
        when no shipping label printer is defined
        """

        picking = self.out_stock_picking
        self._enable_shipping_label_auto_print()
        self.delivery_carrier.printer_id = False
        self.company.company_label_printer = False
        self.env.user.user_label_printer = False
        mock_send_shipping = self._patch_send_shipping()

        with self.assertRaises(UserError):
            picking.send_to_shipper()

        mock_send_shipping.assert_not_called()

    def test_send_to_shipper_products_without_package(self):
        """
        Test send_to_shipper method: UserError is raised before sending the shipment
        when the package must be printed with the label, but some products are not in a package
        """

        picking = self.out_stock_picking
        self._enable_shipping_label_auto_print()
        self.company.print_package_with_label = True
        mock_send_shipping = self._patch_send_shipping()

        with self.assertRaises(UserError):
            picking.send_to_shipper()

        mock_send_shipping.assert_not_called()

    def test_send_to_shipper_prints_package_after_label(self):
        """
        Test send_to_shipper method: the package report is printed after the shipping label
        """

        picking = self.out_stock_picking
        picking.move_line_ids.result_package_id = self.package
        package_report = self.env.ref('stock.action_report_package_barcode')
        self._enable_shipping_label_auto_print()
        self.company.write({
            'print_package_with_label': True,
            'printnode_package_report': package_report.id,
        })
        self._patch_send_shipping()

        with self.cr.savepoint(), patch.object(type(self.printer), 'printnode_print_b64') \
                as mock_printnode_print_b64, patch.object(type(self.printer), 'printnode_print') \
                as mock_printnode_print:
            picking.send_to_shipper()

            shipping_label = picking.shipping_label_ids
            document = shipping_label.label_ids.document_id
            source_document = shipping_label.mapped('display_name')
            self.assertEqual(shipping_label.label_ids.package_id, self.package)

            mock_printnode_print_b64.assert_called_once_with(
                document.datas.decode('ascii'),
                {
                    'title': document.name,
                    'type': 'qweb-pdf',
                    'size': self.delivery_carrier.autoprint_paperformat_id,
                    'package_id': self.package,
                    'source_document': source_document,
                },
            )
            mock_printnode_print.assert_called_once_with(
                package_report,
                self.package,
                data={'source_document': source_document},
            )

    def test_send_to_shipper_prints_attachments(self):
        """
        Test send_to_shipper method: attachments of the picking are printed
        when no shipping label is created
        """

        picking = self.out_stock_picking
        self._enable_shipping_label_auto_print()
        # The carrier message has no tracking number, so no shipping label is created
        self._patch_send_shipping(message_body='Shipment created')

        with self.cr.savepoint(), patch.object(type(self.printer), 'printnode_print_b64') \
                as mock_printnode_print_b64:
            # Expected nothing to be printed while printing from attachments is disabled
            picking.send_to_shipper()
            mock_printnode_print_b64.assert_not_called()

            # Expected all recent attachments of the picking to be printed
            self.company.print_sl_from_attachment = True
            picking.send_to_shipper()

            attachments = self.env['ir.attachment'].search([
                ('res_model', '=', picking._name),
                ('res_id', '=', picking.id),
            ])
            self.assertFalse(picking.shipping_label_ids)
            self.assertEqual(len(attachments), 2)
            self.assertCountEqual(
                mock_printnode_print_b64.call_args_list,
                [self._get_attachment_print_call(attachment, 'qweb-pdf') for attachment in attachments],
            )

    def test_send_to_shipper_prints_return_label(self):
        """
        Test send_to_shipper method: the return label is printed after the shipping label
        when the carrier generates return labels on delivery
        """

        picking = self.out_stock_picking
        self._enable_shipping_label_auto_print()
        self.delivery_carrier.return_label_on_delivery = True
        self._patch_send_shipping()

        with self.cr.savepoint(), patch.object(type(self.printer), 'printnode_print_b64') \
                as mock_printnode_print_b64:
            picking.send_to_shipper()

            shipping_label = picking.shipping_label_ids
            return_label = shipping_label.return_label_ids.document_id
            self.assertEqual(len(shipping_label), 1)
            self.assertEqual(
                return_label.name,
                f'{self.delivery_carrier.get_return_label_prefix()}-{RETURN_TRACKING_NUMBER}.pdf',
            )
            self.assertEqual(
                mock_printnode_print_b64.call_args_list,
                [
                    self._get_label_print_call(shipping_label),
                    self._get_label_print_call(shipping_label, return_label),
                ],
            )

    def test_get_label_attachments(self):
        """
        Test _get_label_attachments method: labels are not linked to packages
        when the number of labels differs from the number of packages
        """

        picking = self.out_stock_picking
        message = self._post_shipping_label_message(
            picking,
            ['LabelShipping-1.pdf', 'LabelShipping-2.pdf'],
        )
        expected_label_attachments = [
            (0, 0, {'document_id': attachment.id}) for attachment in message.attachment_ids
        ]

        # Products are not in packages
        self.assertCountEqual(picking._get_label_attachments(message), expected_label_attachments)

        # One package for two labels
        picking.move_line_ids.result_package_id = self.package
        self.assertCountEqual(picking._get_label_attachments(message), expected_label_attachments)

    def test_get_label_attachments_with_packages(self):
        """
        Test _get_label_attachments method: labels are linked to packages
        when the number of labels equals the number of packages
        """

        picking = self.out_stock_picking
        picking.move_line_ids.result_package_id = self.env['stock.package'].create({'name': 'Test package 1'})
        picking.move_line_ids = [(0, 0, {
            'product_id': self.product.id,
            'quantity': 1,
            'location_id': self.source_location.id,
            'location_dest_id': self.location_dest.id,
            'result_package_id': self.env['stock.package'].create({'name': 'Test package 2'}).id,
        })]
        first_package, second_package = picking.move_line_ids.result_package_id

        # Delivery carriers post labels in the order of the picking packages
        message = self._post_shipping_label_message(
            picking,
            ['LabelShipping-1.pdf', 'LabelShipping-2.pdf'],
        )
        first_label, second_label = message.attachment_ids

        # In the transaction of posting, the message keeps the labels in the posting order,
        # so the first label is expected to be linked to the last package
        self.assertEqual(first_label.name, 'LabelShipping-1.pdf')
        self.assertCountEqual(
            picking._get_label_attachments(message),
            [
                (0, 0, {'document_id': first_label.id, 'package_id': second_package.id}),
                (0, 0, {'document_id': second_label.id, 'package_id': first_package.id}),
            ],
        )

    def test_get_label_attachments_with_exclusion_marker(self):
        """
        Test _get_label_attachments method: attachments with the exclusion marker
        of the delivery carrier in the name are excluded
        """

        picking = self.out_stock_picking
        message = self._post_shipping_label_message(
            picking,
            ['LabelShipping-1.pdf', 'CommercialInvoice.pdf'],
        )
        label = message.attachment_ids.filtered(lambda attachment: attachment.name == 'LabelShipping-1.pdf')
        self.delivery_carrier.exclusion_marker = ' Invoice '

        # Expected all attachments while the exclusion is disabled
        self.assertCountEqual(
            picking._get_label_attachments(message),
            [(0, 0, {'document_id': attachment.id}) for attachment in message.attachment_ids],
        )

        # Expected the marker to be found in any case and without surrounding spaces
        self.delivery_carrier.exclude_invoice_printing = True
        self.assertEqual(picking._get_label_attachments(message), [(0, 0, {'document_id': label.id})])

    def test_get_message_to_parse(self):
        """
        Test _get_message_to_parse method
        """

        picking = self.out_stock_picking
        message_1 = picking.message_post(body='Tracking Number: TRK0001')
        message_2 = picking.message_post(body='Tracking Number: TRK0002')
        picking.message_post(body='Message without tracking number')
        picking.message_post(body='Comment about TRK0001', message_type='comment')
        self.test_stock_picking.message_post(body='Tracking Number: TRK0001')

        # Expected only notifications of the picking with the tracking number
        self.assertEqual(picking._get_message_to_parse(['TRK0001']), message_1)

        # Expected notifications with any of the tracking numbers
        self.assertEqual(picking._get_message_to_parse(['TRK0001', 'TRK0002']), message_1 | message_2)

        # Expected no messages without tracking numbers
        self.assertFalse(picking._get_message_to_parse([]))

    def test_get_message_to_parse_return_label(self):
        """
        Test _get_message_to_parse method: return label messages are found by the attachment
        when the carrier generates return labels on delivery
        """

        picking = self.out_stock_picking
        label_message = self._post_shipping_label_message(picking, [f'LabelShipping-{TRACKING_NUMBER}.pdf'])
        return_label_message = self._post_return_label_message(picking)
        self._post_return_label_message(self.test_stock_picking)
        picking.message_post(
            body='Comment with a return label',
            message_type='comment',
            attachments=[(f'{self.delivery_carrier.get_return_label_prefix()}-RET0002.pdf', LABEL_CONTENT)],
        )

        # Expected the return label message without the tracking number of the delivery to be ignored
        # while the carrier does not generate return labels on delivery
        self.assertEqual(picking._get_message_to_parse([TRACKING_NUMBER]), label_message)

        # Expected only notifications of the picking, in the posting order: the message after the label one
        # is taken as its return label. The label message gets a later create_date, so only the id keeps the order
        self.delivery_carrier.return_label_on_delivery = True
        self._update_create_date(label_message, self.env.cr.now() + timedelta(minutes=1))
        self.assertEqual(
            picking._get_message_to_parse([TRACKING_NUMBER]).ids,
            [label_message.id, return_label_message.id],
        )

    def test_create_shipping_labels(self):
        """
        Test _create_shipping_labels method
        """

        picking = self.out_stock_picking
        picking.carrier_tracking_ref = TRACKING_NUMBER
        message = self._post_shipping_label_message(picking, [f'LabelShipping-{TRACKING_NUMBER}.pdf'])
        picking.message_post(body=f'Shipment sent with tracking number {TRACKING_NUMBER}')
        self._post_shipping_label_message(picking, ['Document.pdf'], body='Message without tracking number')

        picking._create_shipping_labels()

        # Expected one active label for the message with the tracking number and attachments
        shipping_label = picking.shipping_label_ids
        self.assertEqual(len(shipping_label), 1)
        self.assertEqual(shipping_label.carrier_id, self.delivery_carrier)
        self.assertEqual(shipping_label.tracking_numbers, TRACKING_NUMBER)
        self.assertEqual(shipping_label.label_status, 'active')
        self.assertEqual(shipping_label.label_ids.document_id, message.attachment_ids)
        self.assertFalse(shipping_label.return_label_ids)

    def test_create_shipping_labels_several_tracking_numbers(self):
        """
        Test _create_shipping_labels method: the tracking reference is split by separators
        """

        picking = self.out_stock_picking
        picking.carrier_tracking_ref = 'TRK0001+TRK0002, TRK0003'
        messages = self.env['mail.message']
        for tracking_number in ['TRK0001', 'TRK0002', 'TRK0003']:
            messages |= self._post_shipping_label_message(
                picking,
                [f'LabelShipping-{tracking_number}.pdf'],
                body=f'Tracking Number: {tracking_number}',
            )

        picking._create_shipping_labels()

        # Expected one label for each message, with all tracking numbers of the picking
        shipping_labels = picking.shipping_label_ids
        self.assertEqual(len(shipping_labels), 3)
        self.assertEqual(set(shipping_labels.mapped('tracking_numbers')), {'TRK0001+TRK0002, TRK0003'})
        self.assertEqual([len(label.label_ids) for label in shipping_labels], [1, 1, 1])
        self.assertEqual(shipping_labels.label_ids.document_id, messages.attachment_ids)

    def test_create_shipping_labels_by_keyword(self):
        """
        Test _create_shipping_labels method: messages are found by the company keyword
        """

        picking = self.out_stock_picking
        picking.carrier_tracking_ref = TRACKING_NUMBER
        message = self._post_shipping_label_message(
            picking,
            ['LabelShipping-1.pdf'],
            body='Labels from Test Carrier',
        )
        self.company.company_sl_keyword = 'Test Carrier'

        # Expected the keyword to be ignored while the search by keyword is disabled
        picking._create_shipping_labels()
        self.assertFalse(picking.shipping_label_ids)

        # Expected the label for the message with the keyword
        self.company.print_sl_by_keyword = True
        picking._create_shipping_labels()
        self.assertEqual(picking.shipping_label_ids.label_ids.document_id, message.attachment_ids)

    def test_create_shipping_labels_return_label(self):
        """
        Test _create_shipping_labels method: the return label is linked to the shipping label
        when the carrier generates return labels on delivery
        """

        picking = self.out_stock_picking
        picking.carrier_tracking_ref = TRACKING_NUMBER
        self.delivery_carrier.return_label_on_delivery = True
        label_message = self._post_shipping_label_message(picking, [f'LabelShipping-{TRACKING_NUMBER}.pdf'])
        return_label_message = self._post_return_label_message(picking)

        picking._create_shipping_labels()

        shipping_label = picking.shipping_label_ids
        self.assertEqual(len(shipping_label), 1)
        self.assertEqual(shipping_label.label_ids.document_id, label_message.attachment_ids)
        self.assertEqual(shipping_label.return_label_ids.document_id, return_label_message.attachment_ids)
        self.assertTrue(shipping_label.return_label_ids.is_return_label)

    def test_create_shipping_labels_return_label_previous_shipment(self):
        """
        Test _create_shipping_labels method: the return label of a cancelled shipment is found
        by the attachment, but is not linked to the shipping label of the new shipment
        """

        picking = self.out_stock_picking
        self.delivery_carrier.return_label_on_delivery = True

        # The labels of the cancelled shipment stay in the chatter
        self._post_shipping_label_message(picking, ['LabelShipping-TRK0001.pdf'], body='Tracking Number: TRK0001')
        self._post_return_label_message(picking, tracking_number='RET0001')

        # The picking is sent again
        picking.carrier_tracking_ref = 'TRK0002'
        label_message = self._post_shipping_label_message(
            picking,
            ['LabelShipping-TRK0002.pdf'],
            body='Tracking Number: TRK0002',
        )
        return_label_message = self._post_return_label_message(picking, tracking_number='RET0002')

        picking._create_shipping_labels()

        # Expected one shipping label of the new shipment with its own return label
        shipping_label = picking.shipping_label_ids
        self.assertEqual(len(shipping_label), 1)
        self.assertEqual(shipping_label.label_ids.document_id, label_message.attachment_ids)
        self.assertEqual(shipping_label.return_label_ids.document_id, return_label_message.attachment_ids)

    def test_create_shipping_labels_return_label_same_tracking_number(self):
        """
        Test _create_shipping_labels method: the return label message with the tracking number
        of the delivery is linked to the shipping label and does not create another one
        """

        picking = self.out_stock_picking
        picking.carrier_tracking_ref = TRACKING_NUMBER
        label_message = self._post_shipping_label_message(picking, [f'LabelShipping-{TRACKING_NUMBER}.pdf'])
        return_label_message = self._post_return_label_message(picking, tracking_number=TRACKING_NUMBER)

        # The message is found by the tracking number, even if the carrier does not generate
        # return labels on delivery, and also by the attachment if it does
        for return_label_on_delivery in (False, True):
            with self.subTest(return_label_on_delivery=return_label_on_delivery):
                self.delivery_carrier.return_label_on_delivery = return_label_on_delivery
                picking.shipping_label_ids.unlink()

                picking._create_shipping_labels()

                shipping_label = picking.shipping_label_ids
                self.assertEqual(len(shipping_label), 1)
                self.assertEqual(shipping_label.label_ids.document_id, label_message.attachment_ids)
                self.assertEqual(shipping_label.return_label_ids.document_id, return_label_message.attachment_ids)

    def test_create_shipping_labels_return_labels_several_packages(self):
        """
        Test _create_shipping_labels method: each return label is linked to the shipping label
        posted before it, when the carrier posts both labels for each package
        """

        picking = self.out_stock_picking
        picking.carrier_tracking_ref = 'TRK0001, TRK0002'
        self.delivery_carrier.return_label_on_delivery = True

        # Like USPS, the carrier posts the label and the return label of each package one after another
        expected_labels = []
        for tracking_number, return_tracking_number in [('TRK0001', 'RET0001'), ('TRK0002', 'RET0002')]:
            label_message = self._post_shipping_label_message(
                picking,
                [f'LabelShipping-{tracking_number}.pdf'],
                body=f'Tracking Number: {tracking_number}',
            )
            return_label_message = self._post_return_label_message(picking, tracking_number=return_tracking_number)
            expected_labels.append((label_message.attachment_ids, return_label_message.attachment_ids))

        picking._create_shipping_labels()

        # Expected each return label to be linked once, to its own shipping label
        self.assertCountEqual(
            [(label.label_ids.document_id, label.return_label_ids.document_id) for label in picking.shipping_label_ids],
            expected_labels,
        )

    def _create_label_attachment(self, picking, name):
        """
        Create a shipping label attachment of the picking
        """
        return self.env['ir.attachment'].create({
            'name': name,
            'datas': base64.b64encode(LABEL_CONTENT),
            'res_model': picking._name,
            'res_id': picking.id,
        })

    def _create_shipping_label(self, picking, attachment_name, label_status='active'):
        """
        Create a shipping label of the picking with one label document
        """
        return self.env['shipping.label'].create({
            'carrier_id': self.delivery_carrier.id,
            'picking_id': picking.id,
            'tracking_numbers': TRACKING_NUMBER,
            'label_ids': [(0, 0, {
                'document_id': self._create_label_attachment(picking, attachment_name).id,
            })],
            'label_status': label_status,
        })

    def _enable_shipping_label_auto_print(self):
        """
        Enable automatic printing of shipping labels for the company and the current user
        """
        self.company.write({
            'printnode_enabled': True,
            'auto_send_slp': True,
        })
        self.env.user.printnode_enabled = True

    def _get_attachment_print_call(self, attachment, report_type):
        """
        Expected call of printnode_print_b64 for the attachment of the delivery
        """
        return call(
            attachment.datas.decode('ascii'),
            {
                'title': attachment.name,
                'type': report_type,
                'source_document': self.out_stock_picking.mapped('display_name'),
            },
            check_printer_format=False,
            postcommit=False,
        )

    def _get_label_print_call(self, shipping_label, document=None):
        """
        Expected call of printnode_print_b64 for a document of the shipping label,
        the label document by default
        """
        if document is None:
            document = shipping_label.label_ids.document_id
        return call(
            document.datas.decode('ascii'),
            {
                'title': document.name,
                'type': 'qweb-pdf',
                'size': self.delivery_carrier.autoprint_paperformat_id,
                'source_document': shipping_label.mapped('display_name'),
            },
        )

    def _patch_send_shipping(self, message_body=f'Tracking Number: {TRACKING_NUMBER}'):
        """
        Patch send_shipping method of the delivery carrier. Like delivery carriers do,
        the patched method posts the label to the picking chatter, then the return label
        if the carrier generates return labels on delivery, and returns the tracking number
        """

        def send_shipping(pickings):
            self._post_shipping_label_message(
                pickings,
                [f'LabelShipping-{TRACKING_NUMBER}.pdf'],
                body=message_body,
            )
            if self.delivery_carrier.return_label_on_delivery:
                self._post_return_label_message(pickings)
            return [{'exact_price': 0.0, 'tracking_number': TRACKING_NUMBER}]

        mock_send_shipping = self._create_patch_object(type(self.delivery_carrier), 'send_shipping')
        mock_send_shipping.side_effect = send_shipping
        return mock_send_shipping

    def _post_return_label_message(self, picking, tracking_number=RETURN_TRACKING_NUMBER):
        """
        Post a return label message to the picking chatter. Like delivery carriers do,
        the message contains the tracking number of the return shipment, not of the delivery
        """
        return self._post_shipping_label_message(
            picking,
            [f'{self.delivery_carrier.get_return_label_prefix()}-{tracking_number}.pdf'],
            body=f'Return label generated. Tracking Number: {tracking_number}',
        )

    def _post_shipping_label_message(self, picking, attachment_names, body=f'Tracking Number: {TRACKING_NUMBER}'):
        """
        Post a message with shipping label attachments to the picking chatter
        """
        return picking.message_post(
            body=body,
            attachments=[(name, LABEL_CONTENT) for name in attachment_names],
        )

    def _update_create_date(self, records, date):
        """
        This method is a hack in order to be able to define/redefine the create_date of records
        """
        self.env.flush_all()
        self.env.cr.execute(SQL(
            'UPDATE %s SET create_date = %s WHERE id IN %s',
            SQL.identifier(records._table),
            date,
            tuple(records.ids),
        ))
        self.env.invalidate_all()
