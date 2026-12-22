# SPDX-License-Identifier: GPL-3.0-or-later
"""Standard-library transport checks; no Blender or SolidCraft process required."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

spec = importlib.util.spec_from_file_location('transport', Path(__file__).resolve().parents[1] / 'transport.py')
transport = importlib.util.module_from_spec(spec)
spec.loader.exec_module(transport)


class TransportTests(unittest.TestCase):
    def test_authentication_and_server_error(self):
        requests = []
        class FakeTransport:
            def exchange(self, line):
                request = json.loads(line)
                requests.append(request)
                i = len(requests)
                return (json.dumps(dict(id=request['id'], ok=i == 1,
                                        result={'revision': 7}, error='export failed')) + '\n').encode()
            def close(self):
                pass
        with transport.Client(7878, 'test-secret', transport_factory=FakeTransport) as client:
            self.assertEqual(client.call('document.inspect'), {'revision': 7})
            with self.assertRaisesRegex(transport.ControlError, 'export failed'):
                client.execute('file.export')
        self.assertEqual(requests[0]['token'], 'test-secret')
        self.assertNotIn('token', requests[1])
        self.assertEqual(requests[1]['method'], 'engine.execute')

    def test_poll_uses_bridge_export_and_suppresses_identical_content(self):
        from unittest.mock import patch
        class FakeClient:
            def __init__(self, *args):
                pass
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass
            def call(self, *args):
                return {'name': 'Design', 'bodies': [{'name': 'Cube'}]}
            def execute(self, command, params=None):
                return {'document_id': 'one'}
        bodies = [{'name': 'Cube', 'hash': 'first'}]
        with patch.object(transport, 'Client', FakeClient), patch.object(transport, 'export_snapshot', return_value=bodies):
            first = transport.poll(7878, 'secret', None)
            self.assertIsNone(transport.poll(7878, 'secret', first['revision']))
            bodies[0]['hash'] = 'changed colour'
            changed = transport.poll(7878, 'secret', first['revision'])
            self.assertNotEqual(first['revision'], changed['revision'])

    def fake_design(self):
        from unittest.mock import patch
        sent, state = [], {'name': 'Design', 'active_sketch': None, 'document_id': 'one'}
        class FakeClient:
            def __init__(self, *args):
                pass
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass
            def call(self, *args):
                return state
            def execute(self, command, params=None):
                if command == 'document.revision':
                    if state['document_id'] is None:
                        raise transport.bridge.CommandError('unknown command `document.revision`')
                    return {'document_id': state['document_id']}
                sent.append((command, params))
        patcher = patch.object(transport, 'Client', FakeClient)
        patcher.start()
        self.addCleanup(patcher.stop)
        return sent, state

    def test_select_sends_body_names_to_the_linked_design_only(self):
        sent, state = self.fake_design()
        self.assertEqual(transport.select(7878, 'secret', ('A', 'B'), 'one'), 'sent')
        self.assertEqual(transport.select(7878, 'secret', (), 'one'), 'sent')
        state['active_sketch'] = 0
        self.assertEqual(transport.select(7878, 'secret', ('A',), 'one'), 'sketch')
        state.update(active_sketch=None, document_id='two')
        self.assertEqual(transport.select(7878, 'secret', ('A',), 'one'), 'other')
        self.assertEqual(sent, [
            ('select.set', {'items': [{'type': 'body', 'name': 'A'}, {'type': 'body', 'name': 'B'}]}),
            ('select.clear', None)])

    def test_poll_does_not_export_another_design(self):
        from unittest.mock import patch
        _, state = self.fake_design()
        with patch.object(transport, 'export_snapshot', return_value=[]) as export:
            self.assertEqual(transport.poll(7878, 'secret', None)['design'], 'one')
            state.update(document_id='two', name='Other')
            self.assertEqual(transport.poll(7878, 'secret', None, 'one'), {'other': 'Other'})
            export.assert_called_once()

    def test_design_identity_without_document_revision(self):
        _, state = self.fake_design()
        state.update(document_id=None, path='/designs/part.sc')
        self.assertEqual(transport.select(7878, 'secret', (), 'path:/designs/part.sc'), 'sent')
        self.assertEqual(transport.select(7878, 'secret', (), 'path:/designs/other.sc'), 'other')

    def test_named_colored_mesh_and_content_hash(self):
        xml = '''<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">
        <resources><basematerials id="1"><base name="red" displaycolor="#FF0000FF"/>
        <base name="blue" displaycolor="#0000FFFF"/></basematerials>
        <object id="2" name="Body with spaces" pid="1" pindex="0"><mesh>
        <vertices><vertex x="0" y="0" z="0"/><vertex x="20" y="0" z="0"/>
        <vertex x="0" y="10" z="0"/></vertices><triangles>
        <triangle v1="0" v2="1" v3="2" pid="1" p1="1"/>
        </triangles></mesh></object></resources><build><item objectid="2"/></build></model>'''
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'test.3mf'
            def write(text, comment=b''):
                with zipfile.ZipFile(path, 'w') as z:
                    z.writestr('3D/3dmodel.model', text)
                    z.comment = comment
            write(xml)
            body = transport.read_3mf(path)[0]
            self.assertEqual(body['name'], 'Body with spaces')
            self.assertEqual(body['vertices'][1], (.02, 0, 0))
            self.assertEqual(body['colors'], ['#0000FFFF'])
            write(xml, b'irrelevant archive metadata')
            self.assertEqual(body['hash'], transport.read_3mf(path)[0]['hash'])
            write(xml.replace('x="20"', 'x="30"'))
            self.assertNotEqual(body['hash'], transport.read_3mf(path)[0]['hash'])
            write(xml.replace('objectid="2"', 'objectid="2" transform="1 0 0 0 1 0 0 0 1 0 0 0"'))
            with self.assertRaisesRegex(transport.ControlError, 'Transformed'):
                transport.read_3mf(path)

    def test_revision_distinguishes_undo_at_equal_depth(self):
        before = dict(name='Design', path=None, bodies=[], revision=7, undo=3)
        after = dict(before, revision=9)
        self.assertNotEqual(transport.signature(before), transport.signature(after))
        self.assertIsNone(transport.signature({'undo': 3}))


if __name__ == '__main__':
    unittest.main()
