# Copyright 2026 VentorTech OU
# See LICENSE file for full copyright and licensing details.

import base64
import hashlib
import hmac
import json
import psycopg2

from datetime import datetime, timedelta
from unittest.mock import Mock
from urllib.parse import parse_qs, quote_plus, urlsplit

from odoo.exceptions import UserError
from odoo.tests import common, tagged
from odoo.tools import mute_logger

from ..models import printnode_printer as printer_module
from .common import TestPrintNodeCommon


@tagged('post_install', '-at_install', 'pn_secure_printing')  # can be run by test-tag
class TestPrintNodeSecurePrinting(TestPrintNodeCommon):
    """
    Tests of secure printing: print job storage, signed content URLs and content retrieval
    """

    def setUp(self):
        # The base fixture creates an account. Odoo blocks requests to PrintNode in tests, and on a
        # failed request the account sets its printers offline and retries with 1, 2 and 4 s pauses.
        Account = type(self.env['printnode.account'])
        self._create_patch_object(Account, 'import_devices')
        send_request = self._create_patch_object(Account, '_send_printnode_request')
        send_request.return_value = False

        super(TestPrintNodeSecurePrinting, self).setUp()

        self.env.company.secure_printing = True
        self.data = {
            'title': 'Secure document',
            'contentType': 'raw_base64',
            'content': base64.b64encode(b'^XA^FDTest^FS^XZ').decode('ascii'),
        }
        self.now = 1768478400  # 2026-01-15 12:00:00 UTC
        self.secret = 'secure-printing-test-secret'
        params = self.env['ir.config_parameter'].sudo()
        params.set_param('database.secret', self.secret)
        params.set_param('web.base.url', 'https://odoo.example.com')
        params.set_param('printnode_base.printjob_content_url_lifespan', '15')

        # Secure printing writes print jobs in new cursors and commits them. Make those cursors reuse
        # the test transaction, after flushing the settings above so that they see them.
        self.env.flush_all()
        self.registry_enter_test_mode()

    def _create_job(self, **values):
        """
        Create a print job of the default document, with values overriding its data
        """
        return self.env['printnode.printjob'].create_job(
            dict(self.data, **values), self.printer.id)

    def test_create_job_secure_printing(self):
        """
        Check raw and PDF content, as base64 string or bytes, is stored in an attachment of the print job
        """
        for content_type, content, mimetype in [
            ('raw_base64', b'^XA^FDTest^FS^XZ', 'text/plain'),
            ('pdf_base64', b'%PDF-1.4\n%%EOF', 'application/pdf'),
        ]:
            for as_bytes in (False, True):
                with self.subTest(content_type=content_type, as_bytes=as_bytes):
                    encoded = base64.b64encode(content)
                    job = self._create_job(
                        contentType=content_type,
                        content=encoded if as_bytes else encoded.decode('ascii'))
                    attachment = job.attachment_id
                    self.assertTrue(attachment)
                    self.assertEqual(base64.b64decode(attachment.datas), content)
                    self.assertEqual(attachment.mimetype, mimetype)
                    self.assertEqual(attachment.name, self.data['title'])
                    self.assertEqual((attachment.res_model, attachment.res_id), (job._name, job.id))
                    self.assertEqual(job.printer_id, self.printer)
                    self.assertNotIn('content', json.loads(job.debug_info))

    def test_create_job_secure_printing_without_title(self):
        """
        Check the attachment is named after the print job when the job has no title
        """
        job = self._create_job(title=False)
        self.assertEqual(job.attachment_id.name, f'printnode_printjob_{job.id}')

    def test_create_job_without_secure_content(self):
        """
        Check no attachment is created with secure printing off or without content
        """
        for enabled, content in [(False, self.data['content']), (True, ''), (True, None)]:
            with self.subTest(enabled=enabled, content=content):
                self.env.company.secure_printing = enabled
                self.assertFalse(self._create_job(content=content).attachment_id)

    def test_unlink_secure_printjob(self):
        """
        Check deleting a print job deletes its attachment
        """
        job = self._create_job()
        attachment = job.attachment_id
        job.unlink()
        self.assertFalse(job.exists())
        self.assertFalse(attachment.exists())

    def test_clean_secure_printjobs(self):
        """
        Check cleaning removes old print jobs with their attachments and keeps recent ones
        """
        old_job = self._create_job()
        recent_job = self._create_job()
        old_attachment = old_job.attachment_id
        recent_attachment = recent_job.attachment_id
        self.env.cr.execute(
            'UPDATE printnode_printjob SET create_date = %s WHERE id = %s',
            (datetime.now() - timedelta(days=16), old_job.id),
        )
        self.env['printnode.printjob'].clean_printjobs(older_than_days=15)
        self.assertFalse(old_job.exists())
        self.assertFalse(old_attachment.exists())
        self.assertTrue(recent_job.exists())
        self.assertTrue(recent_attachment.exists())

    def test_post_printnode_job_secure_printing(self):
        """
        Check PrintNode gets a content URL instead of the document, and the print job keeps
        the document and gets the PrintNode job ID
        """
        post = self._create_patch_object(printer_module.requests, 'post')
        post.return_value = Mock(status_code=201)

        for printnode_id, content_type, uri_type in [
            (456, 'pdf_base64', 'pdf_uri'),
            (457, 'raw_base64', 'raw_uri'),
        ]:
            with self.subTest(content_type=content_type):
                post.reset_mock()
                post.return_value.json.return_value = printnode_id
                data = dict(self.data, contentType=content_type,
                            report_name='Test report', source_document='SO001')

                result = self.printer._post_printnode_job(data)

                self.assertEqual(result, printnode_id)
                job = self.env['printnode.printjob'].search([('printnode_id', '=', str(printnode_id))])
                self.assertEqual(len(job), 1)
                self.assertEqual(job.attachment_id.datas, self.data['content'].encode())
                payload = post.call_args.kwargs['json']
                self.assertEqual(payload['contentType'], uri_type)
                self.assertEqual(urlsplit(payload['content']).path,
                                 f'/dpc/{quote_plus(self.env.cr.dbname)}/printjob/{job.id}/content')
                self.assertNotIn('report_name', payload)
                self.assertNotIn('source_document', payload)

    @mute_logger('odoo.addons.printnode_base.models.printnode_printer')
    def test_post_printnode_job_secure_printing_job_not_created(self):
        """
        Check the job is not sent to PrintNode when its print job cannot be created
        """
        create_job = self._create_patch_object(type(self.env['printnode.printjob']), 'create_job')
        create_job.side_effect = psycopg2.OperationalError('could not create the print job')
        post = self._create_patch_object(printer_module.requests, 'post')

        with self.assertRaisesRegex(UserError, 'Cannot create the print job'):
            self.printer._post_printnode_job(self.data.copy())

        post.assert_not_called()

    def test_build_printjob_content_url(self):
        """
        Check the content URL points to web.base.url and is signed with database.secret for its lifespan
        """
        # Patch the module reference in printnode_printer only, not time.time() of the whole server
        self._create_patch_object(printer_module, 'time').time.return_value = self.now

        parsed = urlsplit(self.printer._build_printjob_content_url(123))

        expires = str(self.now + 15 * 60)
        signature = hmac.new(self.secret.encode(), f'123:{expires}'.encode(), hashlib.sha256).hexdigest()
        self.assertEqual((parsed.scheme, parsed.netloc), ('https', 'odoo.example.com'))
        self.assertEqual(parsed.path, f'/dpc/{quote_plus(self.env.cr.dbname)}/printjob/123/content')
        self.assertEqual(parse_qs(parsed.query), {'expires': [expires], 'signature': [signature]})

    def test_mask_content_url(self):
        """
        Check logs get the content URL without its signature, which gives access to the document
        """
        url = self.printer._build_printjob_content_url(123)
        signature = parse_qs(urlsplit(url).query)['signature'][0]

        masked = urlsplit(self.printer._mask_content_url(url))

        self.assertEqual(masked.path, urlsplit(url).path)
        self.assertEqual(parse_qs(masked.query)['signature'], ['***'])
        self.assertEqual(parse_qs(masked.query)['expires'], parse_qs(urlsplit(url).query)['expires'])
        self.assertNotIn(signature, masked.geturl())


@tagged('post_install', '-at_install', 'pn_secure_printing')  # can be run by test-tag
class TestPrintNodeSecurePrintingRoute(common.HttpCase):
    """
    Tests of the route the PrintNode client downloads secure print job content from
    """

    def setUp(self):
        super(TestPrintNodeSecurePrintingRoute, self).setUp()

        # The auth='none' route is served on a readonly cursor, and add_env opens a read/write one
        # inside it. Test cursors cannot nest like that, so run as a server without a read replica.
        self.set_registry_readonly_mode(False)

        self.env.company.secure_printing = True
        self.content = b'^XA^FDTest^FS^XZ'
        self.job = self._create_job()

    def _create_job(self, content_type='raw_base64', content=None):
        """
        Create a print job of the given content, the default document if none, no content if empty
        """
        content = self.content if content is None else content
        return self.env['printnode.printjob'].create_job({
            'title': 'Secure document',
            'contentType': content_type,
            'content': base64.b64encode(content).decode('ascii') if content else False,
        })

    def _get_content_url(self, job_id):
        """
        Signed content URL of the print job. HttpCase points web.base.url to the test server.
        """
        return self.env['printnode.printer']._build_printjob_content_url(job_id)

    def test_get_printjob_content(self):
        """
        Check the route returns the stored raw or PDF content with its type and length for a signed URL
        """
        for content_type, content, mimetype in [
            ('raw_base64', self.content, 'text/plain'),
            ('pdf_base64', b'%PDF-1.4\n%%EOF', 'application/pdf'),
        ]:
            with self.subTest(content_type=content_type):
                job = self._create_job(content_type, content)

                response = self.url_open(self._get_content_url(job.id))

                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.content, content)
                self.assertEqual(response.headers['Content-Type'], mimetype)
                self.assertEqual(response.headers['Content-Length'], str(len(content)))

    def test_get_printjob_content_unsigned(self):
        """
        Check the route rejects a URL without the signature and the expiration time
        """
        response = self.url_open(f'/dpc/{quote_plus(self.env.cr.dbname)}/printjob/{self.job.id}/content')

        self.assertEqual(response.status_code, 400)
        self.assertIn('The URL has expired or is unsigned', response.text)

    def test_get_printjob_content_other_job(self):
        """
        Check the signature of one print job does not give access to another one
        """
        other_job = self._create_job()
        query = urlsplit(self._get_content_url(self.job.id)).query

        response = self.url_open(f'/dpc/{quote_plus(self.env.cr.dbname)}/printjob/{other_job.id}/content?{query}')

        self.assertEqual(response.status_code, 400)
        self.assertIn('Signature is invalid', response.text)

    def test_get_printjob_content_job_id_prefix(self):
        """
        Check the signature of a print job does not open a job whose ID is the beginning of its ID,
        with the rest of the ID moved to the expiration time
        """
        url = urlsplit(self._get_content_url(int(f'{self.job.id}7')))
        query = {key: value[0] for key, value in parse_qs(url.query).items()}
        query['expires'] = '7' + query['expires']

        response = self.url_open(f'/dpc/{quote_plus(self.env.cr.dbname)}/printjob/{self.job.id}/content', params=query)

        self.assertEqual(response.status_code, 400)
        self.assertIn('Signature is invalid', response.text)

    def test_get_printjob_content_tampered_expiration(self):
        """
        Check the signature does not allow extending the expiration time of a URL
        """
        url = urlsplit(self._get_content_url(self.job.id))
        query = {key: value[0] for key, value in parse_qs(url.query).items()}
        query['expires'] = str(int(query['expires']) + 60)

        response = self.url_open(url.path, params=query)

        self.assertEqual(response.status_code, 400)
        self.assertIn('Signature is invalid', response.text)

    def test_get_printjob_content_expired(self):
        """
        Check the route rejects a URL after its lifespan
        """
        # A negative lifespan signs a URL that has already expired
        self.env['ir.config_parameter'].sudo().set_param('printnode_base.printjob_content_url_lifespan', '-1')

        response = self.url_open(self._get_content_url(self.job.id))

        self.assertEqual(response.status_code, 400)
        self.assertIn('URL has expired', response.text)
        self.assertNotIn('unsigned', response.text)

    def test_get_printjob_content_invalid_expiration(self):
        """
        Check the route rejects a non-numeric expiration time instead of failing with a server error
        """
        url = urlsplit(self._get_content_url(self.job.id))
        query = {key: value[0] for key, value in parse_qs(url.query).items()}
        query['expires'] = 'tomorrow'

        response = self.url_open(url.path, params=query)

        self.assertEqual(response.status_code, 400)
        self.assertIn('The URL has an invalid expiration time', response.text)

    def test_get_printjob_content_non_ascii_signature(self):
        """
        Check the route rejects a non-ASCII signature instead of failing with a server error
        """
        url = urlsplit(self._get_content_url(self.job.id))
        query = {key: value[0] for key, value in parse_qs(url.query).items()}
        query['signature'] = 'подпись'

        response = self.url_open(url.path, params=query)

        self.assertEqual(response.status_code, 400)
        self.assertIn('Signature is invalid', response.text)

    def test_get_printjob_content_unknown_database(self):
        """
        Check the route returns 404 for a database that is not served, without loading its registry
        """
        query = urlsplit(self._get_content_url(self.job.id)).query

        response = self.url_open(f'/dpc/pn_no_such_database/printjob/{self.job.id}/content?{query}')

        self.assertEqual(response.status_code, 404)
        self.assertIn('Database not found', response.text)

    def test_get_printjob_content_deleted_job(self):
        """
        Check the route returns 404 for a signed URL of a deleted print job
        """
        url = self._get_content_url(self.job.id)
        self.job.unlink()

        response = self.url_open(url)

        self.assertEqual(response.status_code, 404)
        self.assertIn('Printjob not found', response.text)

    def test_get_printjob_content_without_content(self):
        """
        Check the route rejects a print job that has no stored content
        """
        job = self._create_job(content=b'')

        response = self.url_open(self._get_content_url(job.id))

        self.assertEqual(response.status_code, 400)
        self.assertIn('Printjob has no content', response.text)

    def test_get_printjob_content_invalid_type(self):
        """
        Check the route serves only text and PDF content
        """
        self.job.attachment_id.mimetype = 'image/png'

        response = self.url_open(self._get_content_url(self.job.id))

        self.assertEqual(response.status_code, 400)
        self.assertIn('Printjob has an invalid content type', response.text)
