# SPDX-License-Identifier: GPL-3.0-or-later
"""Dutchman Link: local SolidCraft live mesh link."""
import queue
import threading
import time
import uuid

import bpy
from bpy.app.handlers import persistent
from bpy.props import BoolProperty, FloatProperty, IntProperty, PointerProperty, StringProperty

from . import transport

_runtime = None
# A load ended the link; say so in the file that was loaded.
_ended_by_load = False


def _remove_object(obj):
    mesh = obj.data
    bpy.data.objects.remove(obj, do_unlink=True)
    if mesh.users == 0:
        materials = list(mesh.materials)
        bpy.data.meshes.remove(mesh)
        for mat in materials:
            if mat and mat.get('dutchman_generated') and mat.users == 0:
                bpy.data.materials.remove(mat)


def _color_material(color):
    name = 'SolidCraft ' + color
    mat = next((m for m in bpy.data.materials
                if m.get('dutchman_color') == color), None)
    if mat is None:
        mat = bpy.data.materials.new(name)
        raw = color.lstrip('#')
        rgba = [int(raw[i:i+2], 16) / 255 for i in range(0, len(raw), 2)]
        if len(rgba) == 3:
            rgba.append(1.0)
        # 3MF display colours are sRGB; Blender material values are linear.
        mat.diffuse_color = [x / 12.92 if x <= .04045 else ((x + .055) / 1.055) ** 2.4
                             for x in rgba[:3]] + [rgba[3]]
        mat.use_nodes = True
        mat.node_tree.nodes.get('Principled BSDF').inputs['Base Color'].default_value = mat.diffuse_color
        mat['dutchman_generated'] = True
        mat['dutchman_color'] = color
    return mat


class LinkSession:
    # Undo, redo, and file loading replace Blender's data, so a session holds no reference to any
    # of it: the scene and the collection are looked up again by id every time.
    def __init__(self, scene, port, token):
        self.scene_uid = scene.session_uid
        # Marks this link's collection, which undo and redo may bring back under another id.
        self.key = uuid.uuid4().hex
        self.collection_uid = None
        self.generation = 0
        self.undone = False
        self.port, self.token = port, token
        self.revision = None
        self.results = queue.Queue(maxsize=1)
        self.busy = False
        self.next_poll = 0
        self.active = True
        self.updates = 0
        # The imported design's id, and the name of another design while that one is active.
        self.design = None
        self.waiting = None
        self.error = None
        # Body names last sent to SolidCraft's selection; empty until something is picked here.
        self.selected = ()
        self.select_after = 0
        self.selection_error = None
        self.sketch_open = False
        # Set when Blender's selection changed for some other reason than a pick: take it as the
        # new starting point after the next poll, and send nothing before that.
        self.rebase = False

    @property
    def scene(self):
        return next((s for s in bpy.data.scenes if s.session_uid == self.scene_uid), None)

    @property
    def collection(self):
        if self.collection_uid is None:
            return None
        ours = [c for c in bpy.data.collections if c.get('dutchman_session') == self.key]
        return next((c for c in ours if c.session_uid == self.collection_uid),
                    ours[0] if ours else None)

    def reverted(self):
        """After undo or redo: the linked meshes may be older than the design, so import again."""
        self.generation += 1
        self.revision = None
        self.undone = True
        self.rebase = True
        self.next_poll = 0

    def picked(self):
        """Names of the linked bodies selected in Blender; a duplicated object adds nothing."""
        collection, scene = self.collection, self.scene
        context = bpy.context
        layer = context.view_layer if context.scene == scene else scene.view_layers[0]
        return tuple(sorted({
            o['dutchman_body'] for o in collection.objects
            if 'dutchman_body' in o and o.name in layer.objects and o.select_get(view_layer=layer)}))

    def request_selection(self, names):
        port, token, design, results = self.port, self.token, self.design, self.results
        generation = self.generation
        def work():
            try:
                value = (names, transport.select(port, token, names, design), False)
                error = None
            except Exception as exc:
                # A command SolidCraft refused stays refused; anything else is worth another try.
                refused = (isinstance(exc, transport.bridge.CommandError)
                           and not isinstance(exc, (transport.bridge.BusyError,
                                                    transport.bridge.RunningError)))
                value, error = (names, 'failed', refused), str(exc) or type(exc).__name__
            results.put(('select', generation, value, error))
        self.busy = True
        threading.Thread(target=work, name='Dutchman socket', daemon=True).start()

    def request(self):
        # Capture plain Python values only. This worker never accesses bpy.
        port, token, previous, results = self.port, self.token, self.revision, self.results
        design = self.design
        generation = self.generation
        def work():
            try:
                result = ('poll', generation, transport.poll(port, token, previous, design), None)
            except Exception as exc:
                result = ('poll', generation, None, str(exc) or type(exc).__name__)
            results.put(result)
        self.busy = True
        threading.Thread(target=work, name='Dutchman socket', daemon=True).start()

    def apply(self, snapshot):
        scene = self.scene
        settings = scene.dutchman_link
        collection = self.collection
        if collection is None:
            collection = bpy.data.collections.new('SolidCraft: ' + snapshot['name'])
            collection['dutchman_session'] = self.key
            scene.collection.children.link(collection)
            self.collection_uid = collection.session_uid
        staging = bpy.data.collections.new('Dutchman staging')
        scene.collection.children.link(staging)
        staging.hide_viewport = True
        staging.hide_render = True
        staged = []
        try:
            # Build the whole snapshot before touching linked objects.
            for body in snapshot['bodies']:
                mesh = bpy.data.meshes.new(body['name'])
                obj = bpy.data.objects.new(body['name'], mesh)
                staging.objects.link(obj)
                staged.append(obj)
                mesh.from_pydata(body['vertices'], [], body['faces'])
                mesh.update()
                colors = list(dict.fromkeys(body['colors']))
                for color in colors:
                    mesh.materials.append(_color_material(color))
                indices = {c: i for i, c in enumerate(colors)}
                mesh.polygons.foreach_set('material_index', [indices[c] for c in body['colors']])
                obj['dutchman_body'] = body['name']
                obj['dutchman_hash'] = body['hash']
            existing = {o['dutchman_body']: o for o in collection.objects
                        if 'dutchman_body' in o}
            incoming = {o['dutchman_body'] for o in staged}
            # Only what is about to be replaced or removed must be out of Edit Mode.
            hashes = {o['dutchman_body']: o['dutchman_hash'] for o in staged}
            if any(o.mode != 'OBJECT' and o.get('dutchman_hash') != hashes.get(name)
                   for name, o in existing.items()):
                raise transport.ControlError('Leave Edit Mode to update linked bodies')
            for obj in staged:
                old = existing.get(obj['dutchman_body'])
                if old is None:
                    collection.objects.link(obj)
                    staging.objects.unlink(obj)
                    obj.name = obj['dutchman_body']
                elif old.get('dutchman_hash') != obj['dutchman_hash']:
                    mesh = obj.data
                    if settings.keep_materials:
                        mesh.materials.clear()
                        for slot in old.material_slots:
                            mesh.materials.append(slot.material)
                        # Preserve face assignments when topology still corresponds.
                        previous = [p.material_index for p in old.data.polygons]
                        for i, poly in enumerate(mesh.polygons):
                            poly.material_index = min(previous[i] if i < len(previous) else 0,
                                                      max(0, len(mesh.materials) - 1))
                    old_mesh = old.data
                    old.data = mesh
                    old['dutchman_hash'] = obj['dutchman_hash']
                    if old_mesh.users == 0:
                        bpy.data.meshes.remove(old_mesh)
            for name, obj in existing.items():
                if name not in incoming:
                    _remove_object(obj)
            collection.name = 'SolidCraft: ' + snapshot['name']
            self.design = snapshot.get('design')
            self.revision = snapshot['revision']
            self.updates += 1
        finally:
            for obj in list(staging.objects):
                _remove_object(obj)
            bpy.data.collections.remove(staging)
            for mat in list(bpy.data.materials):
                if mat.get('dutchman_generated') and mat.users == 0:
                    bpy.data.materials.remove(mat)

    def tick(self):
        if not self.active:
            return None
        try:
            return self.step()
        except Exception as exc:
            # A timer that raises is dropped without a word; report it and carry on.
            scene = self.scene
            if scene is not None:
                scene.dutchman_link.status = 'Error: ' + (str(exc) or type(exc).__name__)[:220]
                self.next_poll = time.monotonic() + scene.dutchman_link.interval
            _redraw()
            return .05

    def step(self):
        scene = self.scene
        if scene is None:
            return end('Unlinked: the linked scene was deleted')
        if self.collection_uid is not None:
            collection = self.collection
            if collection is not None and collection in scene.collection.children_recursive:
                self.collection_uid = collection.session_uid
            elif self.undone:
                # Undone to before the first import: import again.
                self.collection_uid = None
            else:
                return end('Unlinked: the linked collection was deleted')
        self.undone = False
        settings = scene.dutchman_link
        if self.busy:
            try:
                kind, generation, value, error = self.results.get_nowait()
            except queue.Empty:
                return .05
            self.busy = False
            # A reply to a request made before an undo or redo is out of date.
            if generation == self.generation:
                if kind == 'select':
                    self.selection_done(value, error, settings)
                else:
                    self.next_poll = time.monotonic() + settings.interval
                    self.poll_done(value, error, settings)
                self.describe(settings)
        if not settings.sync_selection:
            self.selected, self.selection_error, self.sketch_open = (), None, False
        elif (not self.busy and not self.rebase and self.waiting is None
              and self.collection is not None and time.monotonic() >= self.select_after):
            names = self.picked()
            if names != self.selected:
                self.request_selection(names)
            else:
                self.sketch_open = False
        if not self.busy and time.monotonic() >= self.next_poll:
            self.request()
        _redraw()
        return .05

    def selection_done(self, value, error, settings):
        names, outcome, refused = value
        self.sketch_open = outcome == 'sketch'
        if outcome == 'sent':
            self.selected, self.selection_error = names, None
            return
        if error:
            self.selection_error = error
        if refused:
            self.selected = names
            return
        if outcome == 'other':
            # The pick was made for a design that is not active; it is dropped on return.
            self.rebase = True
            self.next_poll = 0
            return
        # Try again soon, however long the poll interval is.
        self.select_after = time.monotonic() + min(settings.interval, 5)

    def poll_done(self, value, error, settings):
        self.error = error
        if error:
            return
        if value is not None and 'other' in value:
            self.waiting, self.rebase = value['other'], True
            return
        self.waiting = None
        keep_pick = False
        if value is not None:
            # A pick made here and not sent yet is kept. Any other change to the selection
            # comes from the import itself, and must not replace what is selected there.
            keep_pick = (settings.sync_selection and not self.rebase
                         and self.collection is not None and self.picked() != self.selected)
            self.apply(value)
        if (value is not None or self.rebase) and not keep_pick and self.collection is not None:
            self.selected, self.rebase = self.picked(), False

    def describe(self, settings):
        collection = self.collection
        if self.error:
            text = 'Error: ' + self.error[:220]
        elif self.waiting is not None:
            text = (f'Linked, waiting: SolidCraft shows another design ({self.waiting}). Go back to '
                    'the linked one, or Unlink and Link to follow this one.')
        elif collection is not None:
            text = f'Linked — {len(collection.objects)} bodies'
            if self.sketch_open:
                text += '. Selection waits: a sketch is open in SolidCraft'
        else:
            return
        if self.selection_error:
            text += '. Selection: ' + self.selection_error[:220]
        settings.status = text


def _redraw():
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()


def end(message):
    """Unlink and say why in every scene, since the linked one may be gone."""
    unlink()
    for scene in bpy.data.scenes:
        scene.dutchman_link.status = message
    _redraw()


def unlink():
    global _runtime
    if _runtime:
        _runtime.active = False
        _runtime.token = ''
        _runtime = None


def link(scene):
    global _runtime
    unlink()
    settings = scene.dutchman_link
    try:
        token = settings.token.strip() or transport.token_path(settings.port).read_text().strip()
        if not token:
            raise transport.ControlError('The control token is empty')
        _runtime = LinkSession(scene, settings.port, token)
        settings.status = 'Connecting…'
        bpy.app.timers.register(_runtime.tick, first_interval=0.0)
        return True
    except Exception as exc:
        settings.status = 'Error: ' + str(exc)[:220]
        return False


class DutchmanSettings(bpy.types.PropertyGroup):
    port: IntProperty(name='Port', default=7878, min=1, max=65535)
    token: StringProperty(name='Token', subtype='PASSWORD', options={'SKIP_SAVE'},
                          description='Leave empty to read the SolidCraft token file automatically')
    interval: FloatProperty(name='Poll interval', default=1.0, min=.1, max=3600, unit='TIME')
    keep_materials: BoolProperty(name='Keep my materials', default=True)
    sync_selection: BoolProperty(name='Highlight in SolidCraft', default=True,
                                 description='Picking or deselecting linked objects here replaces '
                                             'the selection in SolidCraft')
    status: StringProperty(default='Unlinked', options={'SKIP_SAVE'})


class DUTCHMAN_OT_link(bpy.types.Operator):
    bl_idname = 'dutchman.link'
    bl_label = 'Link'
    def execute(self, context):
        link(context.scene)
        return {'FINISHED'}


class DUTCHMAN_OT_unlink(bpy.types.Operator):
    bl_idname = 'dutchman.unlink'
    bl_label = 'Unlink'
    def execute(self, context):
        unlink()
        context.scene.dutchman_link.status = 'Unlinked — imported objects kept'
        return {'FINISHED'}


class DUTCHMAN_PT_link(bpy.types.Panel):
    bl_label = 'Dutchman Link'
    bl_idname = 'DUTCHMAN_PT_link'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Dutchman Link'
    def draw(self, context):
        layout = self.layout
        settings = context.scene.dutchman_link
        col = layout.column()
        col.enabled = _runtime is None
        col.prop(settings, 'port')
        col.prop(settings, 'token')
        if not settings.token:
            col.label(text='Token: automatic from local file', icon='LOCKED')
        layout.operator('dutchman.unlink' if _runtime else 'dutchman.link')
        layout.prop(settings, 'interval')
        layout.prop(settings, 'keep_materials')
        layout.prop(settings, 'sync_selection')
        # Wrap long server errors so the message remains readable in a narrow sidebar.
        import textwrap
        for line in textwrap.wrap(settings.status, width=38):
            layout.label(text=line)


@persistent
def _load_pre(_):
    global _ended_by_load
    _ended_by_load = _runtime is not None
    unlink()


@persistent
def _load_post(_):
    global _ended_by_load
    if _ended_by_load:
        _ended_by_load = False
        end('Unlinked: another file was opened')


@persistent
def _reverted(*_):
    if _runtime:
        _runtime.reverted()


_handlers = (('load_pre', _load_pre), ('load_post', _load_post),
             ('undo_post', _reverted), ('redo_post', _reverted))


_classes = (DutchmanSettings, DUTCHMAN_OT_link, DUTCHMAN_OT_unlink, DUTCHMAN_PT_link)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.dutchman_link = PointerProperty(type=DutchmanSettings)
    for name, handler in _handlers:
        getattr(bpy.app.handlers, name).append(handler)


def unregister():
    unlink()
    for name, handler in _handlers:
        if handler in getattr(bpy.app.handlers, name):
            getattr(bpy.app.handlers, name).remove(handler)
    del bpy.types.Scene.dutchman_link
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
