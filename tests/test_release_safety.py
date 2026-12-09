import logging
import os
import re
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from threading import Barrier
from unittest.mock import patch

from flask import Flask
from sqlalchemy import create_engine, func, select, text

import test_workflows as fixtures
from app.services import db_service as db
from scripts.migrate_release_safety import migrate


class ReleaseSafetyTests(unittest.TestCase):
    setUpClass = classmethod(lambda cls: fixtures.WorkflowTestCase.setUpClass())
    setUp = fixtures.WorkflowTestCase.setUp
    tearDown = fixtures.WorkflowTestCase.tearDown
    authenticate = fixtures.WorkflowTestCase.authenticate
    add_user = fixtures.WorkflowTestCase.add_user
    post_form = fixtures.WorkflowTestCase.post_form

    def test_legacy_and_new_visibility_survive_edits_and_public_rendering(self):
        for kind in ('material', 'demolition'):
            with self.app.app_context():
                save = db.append_material if kind == 'material' else db.append_demolition_property
                old = save({'line_user_id': 'owner', 'location': '和泊町国頭123番地'})
                new = save({'line_user_id': 'owner', 'location': '和泊町国頭123番地',
                            'location_visibility': 'settlement'})
                edit = db.update_material if kind == 'material' else db.update_demolition_property
                images = {'image_urls': '[]'} if kind == 'material' else {'building_photo_urls': '[]'}
                edit(old, 'owner', {**images, 'location': '和泊町国頭456番地', 'location_visibility': 'settlement'})
                edit(new, 'owner', {**images, 'location': '和泊町国頭789番地'})
            prefix = '/materials/' if kind == 'material' else '/materials/demolitions/'
            old_html = self.client.get(prefix + old).get_data(as_text=True)
            new_html = self.client.get(prefix + new).get_data(as_text=True)
            self.assertIn('<dd>和泊町</dd>', old_html)
            self.assertNotIn('<dd>和泊町 国頭</dd>', old_html)
            self.assertIn('<dd>和泊町 国頭</dd>', new_html)
            self.assertNotIn('456番地', old_html)
            self.assertNotIn('789番地', new_html)
        listing = self.client.get('/materials/list').get_data(as_text=True)
        self.assertIn('<dd>和泊町</dd>', listing)
        self.assertIn('<dd>和泊町 国頭</dd>', listing)

    def test_form_keys_and_photo_csp(self):
        keys = []
        for kind in ('material', 'request', 'demolition'):
            response = self.client.get('/materials/register/' + kind)
            html = response.get_data(as_text=True)
            keys.append(re.search(r'name="submission_key" value="([0-9a-f]{32})"', html)[1])
            self.assertIn('name="location_visibility" value="settlement"', html)
            self.assertIn('blob:', response.headers['Content-Security-Policy'].split('img-src ')[1].split(';')[0])
        self.assertEqual(len(set(keys)), 3)

    def test_every_post_type_reuses_receipt_before_uploading(self):
        self.add_user('owner', 'Owner')
        self.authenticate('owner')
        for path, kind in (('/materials/submit', 'offer'), ('/materials/requests/submit', 'request'),
                           ('/materials/demolitions/submit', 'demolition')):
            data = {'submission_key': 'a' * 32, 'title': 'Post', 'property_name': 'Property',
                    'registrant_type': '所有者', 'material_type': '木材', 'quantity_level': '少量',
                    'description': 'Wanted', 'location': '和泊町国頭123',
                    'location_visibility': 'settlement',
                    'image_url': 'https://res.cloudinary.com/demo/image/upload/test.jpg'}
            self.assertEqual(self.post_form(path, data).status_code, 302)
            with patch('app.routes.materials._upload_images') as upload:
                replay = self.post_form(path, data)
                self.assertEqual(replay.status_code, 302)
                upload.assert_not_called()
            with self.app.app_context():
                post_id = db.get_submitted_post('owner', kind, 'a' * 32)
                record = db.get_demolition_property_by_id(post_id) if kind == 'demolition' else db.get_material_by_id(post_id)
                self.assertEqual(record['location_visibility'], 'settlement')
        with self.app.app_context(), db._engine().connect() as conn:
            self.assertEqual(conn.execute(select(func.count()).select_from(db.materials)).scalar(), 2)
            self.assertEqual(conn.execute(select(func.count()).select_from(db.demolition_properties)).scalar(), 1)

    def test_missing_key_and_invalid_key_never_save(self):
        self.add_user('owner', 'Owner')
        self.authenticate('owner')
        for key in ('', 'bad', 'a' * 33):
            response = self.post_form('/materials/requests/submit', {
                'submission_key': key, 'title': 'Post', 'material_type': '木材', 'description': 'Wanted'})
            self.assertIn('/materials/register/request', response.location)
        with self.app.app_context():
            self.assertEqual(db.get_materials(), [])

    def test_failed_save_rolls_back_receipt_and_allows_retry(self):
        data = {'line_user_id': 'owner', 'title': 'Post'}
        with self.app.app_context():
            with patch.object(db, 'append_material', side_effect=RuntimeError('database unavailable')):
                with self.assertRaises(RuntimeError):
                    db.save_post_once(data, 'request', 'b' * 32)
            self.assertIsNone(db.get_submitted_post('owner', 'request', 'b' * 32))
            post_id, created = db.save_post_once(data, 'request', 'b' * 32)
            self.assertTrue(created)
            self.assertEqual(db.save_post_once(data, 'request', 'b' * 32), (post_id, False))
            self.assertTrue(db.save_post_once({**data, 'line_user_id': 'other'}, 'request', 'b' * 32)[1])

    def test_retry_losing_save_race_cleans_only_its_own_images_and_logs_no_inputs(self):
        self.add_user('private-user-id', 'Owner')
        self.authenticate('private-user-id')
        def upload(file, public_id, **kwargs):
            return {'secure_url': f'https://res.cloudinary.com/demo/image/upload/{public_id}.png'}
        def payload():
            return {'submission_key': 'c' * 32, 'title': 'private-title',
                    'material_type': '木材', 'quantity_level': '少量', 'location': '和泊町',
                    'image_files': (BytesIO(b'\x89PNG\r\n\x1a\n' + b'0' * 24), 'private-filename.png')}
        with patch.dict(os.environ, {'CLOUDINARY_CLOUD_NAME': 'demo'}), \
             patch('cloudinary.uploader.upload', side_effect=upload), \
             patch('cloudinary.uploader.destroy', return_value={'result': 'ok'}) as destroy, \
             self.assertLogs(self.app.logger, level=logging.INFO) as logs:
            self.post_form('/materials/submit', payload())
            # Force the second request past the pre-upload lookup, as in a race.
            with patch('app.routes.materials.get_submitted_post', return_value=None):
                self.post_form('/materials/submit', payload())
            destroy.assert_called_once()
            with self.app.app_context(), db._engine().connect() as conn:
                posts = conn.execute(select(db.materials)).all()
                self.assertEqual(len(posts), 1)
                self.assertNotIn(destroy.call_args.args[0], posts[0].image_url)
                self.assertEqual(conn.execute(select(db.image_upload_jobs)).all(), [])
        output = '\n'.join(logs.output)
        for private in ('private-user-id', 'private-title', 'private-filename'):
            self.assertNotIn(private, output)

    def test_upload_failure_does_not_log_upstream_exception_contents(self):
        self.add_user('owner', 'Owner')
        self.authenticate('owner')
        with patch('app.routes.materials._upload_images', side_effect=RuntimeError('private-upstream-token')), \
             self.assertLogs(self.app.logger, level=logging.ERROR) as logs:
            self.post_form('/materials/submit', {'title': 'Post', 'material_type': '木材',
                'quantity_level': '少量', 'location': '和泊町',
                'image_files': (BytesIO(b'photo'), 'photo.png')})
        self.assertNotIn('private-upstream-token', '\n'.join(logs.output))


class ReleaseSchemaTests(unittest.TestCase):
    def test_migration_preserves_existing_addresses_and_is_repeatable(self):
        engine = create_engine('sqlite://')
        try:
            with engine.begin() as conn:
                for table in ('materials', 'demolition_properties'):
                    conn.execute(text(f'CREATE TABLE {table} (location TEXT)'))
                    conn.execute(text(f'INSERT INTO {table} VALUES (:location)'), {'location': 'private address'})
            migrate(engine)
            migrate(engine)
            with engine.connect() as conn:
                for table in ('materials', 'demolition_properties'):
                    self.assertEqual(tuple(conn.execute(text(f'SELECT * FROM {table}')).one()), ('private address', 'town'))
        finally:
            engine.dispose()

    def test_concurrent_save_uses_one_post_and_receipt(self):
        with tempfile.TemporaryDirectory() as directory:
            engine = create_engine('sqlite:///' + directory + '/posts.db')
            app = Flask(__name__)
            app.extensions['database_engine'] = engine
            db.metadata.create_all(engine)
            barrier = Barrier(2)
            def save():
                with app.app_context():
                    barrier.wait(timeout=5)
                    return db.save_post_once({'line_user_id': 'owner', 'title': 'Post'}, 'offer', 'd' * 32)
            try:
                with ThreadPoolExecutor(max_workers=2) as executor:
                    results = list(executor.map(lambda _: save(), range(2)))
                self.assertEqual(len({result[0] for result in results}), 1)
                self.assertEqual(sorted(result[1] for result in results), [False, True])
                with engine.connect() as conn:
                    self.assertEqual(conn.execute(select(func.count()).select_from(db.materials)).scalar(), 1)
                    self.assertEqual(conn.execute(select(func.count()).select_from(db.post_submissions)).scalar(), 1)
                # Reopen the database like a restarted worker; no in-memory guard is needed.
                engine.dispose()
                engine = create_engine('sqlite:///' + directory + '/posts.db')
                app.extensions['database_engine'] = engine
                with app.app_context():
                    self.assertEqual(db.save_post_once({'line_user_id': 'owner', 'title': 'Post'},
                        'offer', 'd' * 32), (results[0][0], False))
            finally:
                engine.dispose()
