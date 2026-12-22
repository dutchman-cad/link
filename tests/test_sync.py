# SPDX-License-Identifier: GPL-3.0-or-later
"""Selection sync and design switching, in Blender, against a stand-in for SolidCraft.

    blender -b --factory-startup --python-exit-code 1 --python tests/test_sync.py

The stand-in answers on a real socket, so the add-on's own transport, control client, and worker
run. It can do what a live SolidCraft cannot be told to: refuse a command or drop the connection.
"""
import importlib.util
import io
import json
from pathlib import Path
import socketserver
import sys
import threading
import time
import unittest
import zipfile

try:
    import bpy
except ImportError:  # unittest discovery outside Blender
    raise unittest.SkipTest('run inside Blender; see the README')

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('dutchman_link', ROOT / '__init__.py',
                                               submodule_search_locations=[str(ROOT)])
addon = importlib.util.module_from_spec(spec)
sys.modules['dutchman_link'] = addon
spec.loader.exec_module(addon)
addon.register()


def model(names):
    objects, items = [], []
    for index, name in enumerate(names, 1):
        x = 3 * index
        vertices = ''.join(f'<vertex x="{a}" y="{b}" z="{c}"/>' for a, b, c in
                           ((x, 0, 0), (x + 1, 0, 0), (x, 1, 0), (x, 0, 1)))
        triangles = ''.join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in
                            ((0, 2, 1), (0, 1, 3), (1, 2, 3), (2, 0, 3)))
        objects.append(f'<object id="{index}" name="{name}"><mesh><vertices>{vertices}</vertices>'
                       f'<triangles>{triangles}</triangles></mesh></object>')
        items.append(f'<item objectid="{index}"/>')
    return ('<model unit="millimeter" '
            'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
            f'<resources>{"".join(objects)}</resources><build>{"".join(items)}</build></model>')


class SolidCraft:
    def __init__(self):
        self.designs = {'one': ['A', 'B', 'C'], 'two': ['A', 'B']}
        self.active = 'one'
        self.selection = []
        self.selects = []  # every select.set and select.clear received
        self.exports = 0
        self.refuse = None  # the error select commands get
        self.drop = False  # close the connection instead of answering a select command

    def inspect(self):
        return {'name': 'Design ' + self.active, 'path': None, 'parameters': [],
                'active_sketch': None, 'bodies': [{'name': n} for n in self.designs[self.active]]}

    def execute(self, command, params):
        if command == 'document.revision':
            return {'document_id': self.active}
        if command == 'file.export':
            with zipfile.ZipFile(params['path'], 'w') as archive:
                archive.writestr('3D/3dmodel.model', model(self.designs[self.active]))
            self.exports += 1
            return {}
        names = [item['name'] for item in params.get('items', [])]
        self.selects.append(names)
        if self.refuse:
            raise ValueError(self.refuse)
        self.selection = names
        return {}


fake = SolidCraft()


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        for line in self.rfile:
            request = json.loads(line)
            reply = dict(id=request['id'], ok=True)
            try:
                if request['method'] == 'document.inspect':
                    reply['result'] = fake.inspect()
                else:
                    command = request['params']['command']
                    if fake.drop and command.startswith('select.'):
                        return
                    reply['result'] = fake.execute(command, request['params']['params'])
            except ValueError as exc:
                reply.update(ok=False, error=str(exc))
            self.wfile.write((json.dumps(reply) + '\n').encode())


server = socketserver.ThreadingTCPServer(('127.0.0.1', 0), Handler)
server.daemon_threads = True
threading.Thread(target=server.serve_forever, daemon=True).start()

scene = bpy.context.scene
settings = scene.dutchman_link
settings.port = server.server_address[1]
settings.token = 'synthetic'
settings.interval = .1


def wait_for(predicate, timeout=10):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        addon._runtime.tick()
        bpy.context.view_layer.update()
        if predicate():
            return
        time.sleep(.01)
    raise AssertionError(f'timed out: status={settings.status!r} selection={fake.selection} '
                         f'selects={fake.selects}')


def run_for(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        addon._runtime.tick()
        time.sleep(.01)


def linked():
    return {o['dutchman_body']: o for o in addon._runtime.collection.objects}


def pick(*names):
    for obj in addon._runtime.collection.objects:
        obj.select_set(obj['dutchman_body'] in names)
    bpy.context.view_layer.update()


def shape():
    return {n: (o.data.as_pointer(), tuple(o.data.vertices[0].co)) for n, o in linked().items()}


assert addon.link(scene)
wait_for(lambda: addon._runtime.collection is not None and len(linked()) == 3)
run_for(.5)
assert fake.selects == [], 'linking alone must not touch the selection'
pick('A')
wait_for(lambda: fake.selection == ['A'])

# A rename or delete in SolidCraft removes a picked object. That must not replace what the user
# has selected over there.
for bodies in (['A2', 'B', 'C'], ['B', 'C']):
    fake.selection, sent = ['C'], len(fake.selects)
    fake.designs['one'] = bodies
    wait_for(lambda: sorted(linked()) == sorted(bodies))
    run_for(.5)
    assert fake.selection == ['C'] and len(fake.selects) == sent, fake.selects[sent:]
    pick(bodies[0])
    wait_for(lambda: fake.selection == [bodies[0]])
print('REBASE OK', flush=True)

# Another design becomes active: nothing is imported from it and nothing is selected in it.
before, sent = shape(), len(fake.selects)
fake.selection, fake.active = [], 'two'
wait_for(lambda: 'another design' in settings.status)
pick('C')
run_for(.5)
assert shape() == before, 'the other design replaced the linked objects'
assert fake.selection == [] and len(fake.selects) == sent, fake.selects[sent:]
# Back again: the pick made meanwhile is the new starting point, not something to send.
fake.selection, fake.active = ['B'], 'one'
wait_for(lambda: settings.status.startswith('Linked —'))
run_for(.5)
assert fake.selection == ['B'] and len(fake.selects) == sent, fake.selects[sent:]
# A pick made before a poll notices the switch is checked against the active design too.
settings.interval = 3600
run_for(.5)
addon._runtime.next_poll = time.monotonic() + 3600
fake.selection, fake.active = [], 'two'
pick('B')
run_for(.5)
assert fake.selection == [] and len(fake.selects) == sent, fake.selects[sent:]
fake.active, settings.interval = 'one', .1
addon._runtime.next_poll = 0
wait_for(lambda: settings.status.startswith('Linked —'))
run_for(.3)
print('OTHER DESIGN OK', flush=True)

# A refused selection says so until a later one succeeds, and is not sent over and over.
fake.refuse = 'no body here'
sent = len(fake.selects)
pick('C')
wait_for(lambda: 'Selection: no body here' in settings.status)
polls = fake.exports
wait_for(lambda: fake.exports >= polls + 3)
assert 'Selection: no body here' in settings.status, settings.status
assert len(fake.selects) == sent + 1, fake.selects[sent:]
fake.refuse = None
pick('B')
wait_for(lambda: fake.selection == ['B'] and 'Selection:' not in settings.status)
# A lost connection does not count as sent: the same pick goes out when it works again.
fake.drop = True
pick('C')
wait_for(lambda: 'Selection:' in settings.status)
fake.drop = False
wait_for(lambda: fake.selection == ['C'] and 'Selection:' not in settings.status)
print('ERRORS OK', flush=True)

# A duplicated object carries the same body name; it is named once.
copy = linked()['C'].copy()
addon._runtime.collection.objects.link(copy)
pick()
wait_for(lambda: fake.selection == [])
pick('C')
wait_for(lambda: fake.selection == ['C'])
assert fake.selects[-1] == ['C'], fake.selects[-1]

addon.unlink()
server.shutdown()
print('DUTCHMAN SYNC PASS', flush=True)
