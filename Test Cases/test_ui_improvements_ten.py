"""Regression checks for dialog geometry, keyboard navigation and catalog photos."""
from pathlib import Path
from tempfile import TemporaryDirectory
import tkinter as tk
from tkinter import ttk
import unittest

from unittest.mock import patch

from appearance_preferences import THEMES
from desktop_app import InputDialog, OnigiriDesktop, OrderComposer, present_popup
from desktop_widgets import AutoScrollbar, RoundedFrame
from test_desktop_ui import gui_display_ready


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


@unittest.skipUnless(gui_display_ready(), 'Display required')
class ImprovementsTenTests(unittest.TestCase):
    def setUp(self):
        data = TemporaryDirectory()
        self.addCleanup(data.cleanup)
        self.app = OnigiriDesktop(Path(data.name) / 'test.db')
        self.addCleanup(self.app.destroy)
        self.owner = self.app.svc.create_user('Test Owner', 'owner', 'Testing123!', 'Owner')

    def test_login_settings_and_quick_actions_keyboard(self):
        app = self.app
        app.show_auth()
        app.save_accessibility({**app.accessibility.options, 'text_size': 150, 'reduced_motion': True})
        fields = [w for w in descendants(app) if isinstance(w, ttk.Entry)]
        for field, value in zip(fields, ('owner', 'Testing123!')):
            field.insert(0, value)
        next(w for w in descendants(app) if isinstance(w, tk.Button)
             and w.cget('text').lower().startswith('log in')).invoke()
        self.assertEqual(app.accessibility.options['text_size'], 150)
        self.assertTrue(app.reduced_motion)
        app.reorder_quick_actions()
        app.update()
        dialog = next(w for w in app.winfo_children() if isinstance(w, tk.Toplevel))
        header = dialog._popup_header
        close = header.winfo_children()[0]
        self.assertEqual(close.winfo_x() + close.winfo_width(), header.winfo_width())
        self.assertEqual((close.winfo_y(), close.winfo_width()), (0, close.winfo_height()))
        tree = next(w for w in descendants(dialog) if isinstance(w, ttk.Treeview))
        first, second = tree.get_children()[:2]
        tree.selection_set(second)
        app.update()
        self.assertNotIn('quick_selected', tree.item(first, 'tags'))
        left, y, width, _ = tree.bbox(second)
        self.assertLessEqual(tree.winfo_width() - width, 4)
        self.assertEqual(tree._aa_rows[(0, 'nw')].winfo_y(), y)
        size = (tree.winfo_width(), tree.winfo_height(), dialog.winfo_height())
        last = tree.get_children()[-1]
        corners = (('nw', 5, 1), ('ne', 0, 1), ('sw', 5, 4), ('se', 0, 4))
        unselected = [tree._aa_corners[name]._corner_photo.get(x, y) for name, x, y in corners]
        expected = tuple(value // 257 for value in tree.winfo_rgb(app._dropdown_palette['SELECTED']))
        for row, edge in ((first, corners[:2]), (last, corners[2:])):
            tree.selection_set(row)
            app.update()
            for name, x, y in edge:
                self.assertEqual(tree._aa_corners[name]._corner_photo.get(x, y), expected)
        tree.selection_set(second)
        app.update()
        self.assertEqual([tree._aa_corners[name]._corner_photo.get(x, y)
                          for name, x, y in corners], unselected)
        self.assertEqual((tree.winfo_width(), tree.winfo_height(), dialog.winfo_height()), size)
        close.focus_force()
        app.update()
        close.event_generate('<Return>')
        self.assertFalse(dialog.winfo_exists())

    def test_catalog_photos_follow_records_and_reuse_cached_images(self):
        app = self.app
        app.user = app.svc.login('owner', 'Testing123!')
        app.svc.load_demo_data(self.owner)
        for page in ('Inventory', 'Recipes'):
            app.show_page(page)
            app.update()
            tree = app.data_tree
            images = {tree.item(row, 'image')[0] for row in tree.get_children()}
            self.assertEqual(len(images), len(tree.get_children()))
            for image in images:
                self.assertEqual(int(app.tk.call('image', 'width', image)), 90)
                self.assertEqual(int(app.tk.call('image', 'height', image)), 90)
            self.assertGreaterEqual(tree.column('#0', 'width'), 90)
            self.assertGreaterEqual(tree.bbox(tree.get_children()[0])[3], 90)
            self.assertEqual(tree.heading('#0', 'text'), 'Image')
            app.table_controls['query'].set('no matching item')
            app.table_controls['query'].set('')
            self.assertEqual(images, {tree.item(row, 'image')[0] for row in tree.get_children()})

    def test_recipe_table_fits_results_and_click_away_clears_focus(self):
        app = self.app
        app.user = app.svc.login('owner', 'Testing123!')
        app.svc.load_demo_data(self.owner)
        for page in ('Recipes', 'Inventory'):
            app.show_page(page)
            app.update()
            tree = app.data_tree
            if page == 'Recipes':
                self.assertEqual(int(tree.cget('height')), len(tree.get_children()))
                app.table_controls['query'].set('salmon')
                app.update()
                self.assertEqual(int(tree.cget('height')), 1)
                app.table_controls['query'].set('')
                app.update()
            row = tree.get_children()[0]
            tree.selection_set(row)
            tree.focus(row)
            tree.focus_force()
            app.update()
            self.assertTrue(tree.instate(['focus']))
            app.body.event_generate('<Button-1>', x=1, y=1)
            app.update()
            self.assertFalse(tree.selection())
            self.assertFalse(tree.focus())
            self.assertFalse(tree.instate(['focus']))
            self.assertEqual(tree._aa_edges['left'].cget('bg'), app._dropdown_palette['BORDER'])

    def test_order_picker_reuses_catalog_photos_at_full_size(self):
        app = self.app
        app.user = app.svc.login('owner', 'Testing123!')
        app.svc.load_demo_data(self.owner)
        app.show_page('Recipes')
        tree = app.data_tree
        images = {tree.records[row]['recipeID']: tree.item(row, 'image')[0]
                  for row in tree.get_children()}
        with patch.object(app, 'wait_window'):
            picker = OrderComposer(app, app.svc.recipes())
        try:
            app.update()
            self.assertEqual(set(picker.recipe_rows), set(images))
            for recipe_id, row in picker.recipe_rows.items():
                photo = next(w for w in row.winfo_children()
                             if isinstance(w, tk.Label) and w.cget('image'))
                self.assertEqual(str(photo.cget('image')), str(images[recipe_id]))
                self.assertGreaterEqual(photo.winfo_width(), 90)
                self.assertGreaterEqual(photo.winfo_height(), 90)

            first_row = next(iter(picker.recipe_rows.values()))
            canvas = first_row.master.master
            list_bottom = canvas.master.winfo_rooty() + canvas.master.winfo_height()
            self.assertGreaterEqual(picker.total.winfo_rooty(), list_bottom)
            for button in ('Cancel', 'Create Order'):
                control = next(w for w in descendants(picker)
                               if isinstance(w, tk.Button) and w.cget('text') == button)
                self.assertGreater(control.winfo_rooty(), picker.total.winfo_rooty())
            scrollbar = next(w for w in canvas.master.winfo_children() if isinstance(w, AutoScrollbar))
            self.assertTrue(scrollbar.winfo_ismapped())
            self.assertGreaterEqual(scrollbar.winfo_y(), canvas.master._round_radius)
            self.assertLessEqual(scrollbar.winfo_y() + scrollbar.winfo_height(),
                                 canvas.master.winfo_height() - canvas.master._round_radius)
            photo = next(w for w in first_row.winfo_children()
                         if isinstance(w, tk.Label) and w.cget('image'))
            spinbox = next(w for w in first_row.winfo_children() if isinstance(w, tk.Spinbox))
            before = canvas.yview()[0]
            photo.event_generate('<MouseWheel>', delta=-120)
            app.update()
            self.assertGreater(canvas.yview()[0], before)
            spinbox.event_generate('<MouseWheel>', delta=120)
            app.update()
            self.assertEqual(canvas.yview()[0], before)
            self.assertTrue(all(var.get() == '0' for var in picker.quantities.values()))
        finally:
            picker.destroy()

    def test_popup_scrollbar_thumbs_have_rounded_ends(self):
        app = self.app
        popup = tk.Toplevel(app)
        try:
            for orient, picture, side, fill in (
                ('vertical', 'thumb', 'right', 'y'),
                ('horizontal', 'hthumb', 'bottom', 'x'),
            ):
                frame = RoundedFrame(popup, width=180, height=120)
                frame.pack()
                frame.pack_propagate(False)
                scrollbar = AutoScrollbar(frame, orient=orient)
                scrollbar.pack(side=side, fill=fill)
                scrollbar.set(0, .5)
                app.update()
                offset = scrollbar.winfo_y() if orient == 'vertical' else scrollbar.winfo_x()
                self.assertEqual(offset, frame._round_radius)
                for suffix in ('', '_active'):
                    image = app._control_images[picture + suffix]
                    for x in (0, image.width() - 1):
                        for y in (0, image.height() - 1):
                            self.assertTrue(image.transparency_get(x, y))
                    self.assertFalse(image.transparency_get(image.width() // 2, image.height() // 2))
        finally:
            popup.destroy()

    def test_wheel_over_popup_fields_scrolls_view_without_changing_values(self):
        app = self.app
        fields = [('text', 'Text', 'sample', 'text'),
                  ('choice', 'Choice', 'First', 'choice', ('First', 'Second'))]
        fields += [(f'field{i}', f'Field {i}', '', 'text') for i in range(30)]
        with patch.object(app, 'wait_window'):
            dialog = InputDialog(app, 'Long form', fields)
        try:
            app.update()
            entry = dialog.controls['text']
            choice = dialog.controls['choice']
            canvas = next(w for w in descendants(dialog)
                          if isinstance(w, tk.Canvas) and w.cget('yscrollcommand'))
            before = canvas.yview()[0]
            entry.event_generate('<MouseWheel>', delta=-120)
            app.update()
            self.assertGreater(canvas.yview()[0], before)
            choice.event_generate('<MouseWheel>', delta=120)
            app.update()
            self.assertEqual(canvas.yview()[0], before)
            self.assertEqual((entry.get(), choice.get()), ('sample', 'First'))
        finally:
            dialog.destroy()

    def test_wheel_over_records_search_scrolls_table(self):
        app = self.app
        app._records_dialog('Many records', [{'id': i} for i in range(80)])
        dialog = next(w for w in app.winfo_children() if isinstance(w, tk.Toplevel))
        try:
            app.update()
            entry = next(w for w in descendants(dialog) if isinstance(w, ttk.Entry))
            tree = next(w for w in descendants(dialog) if isinstance(w, ttk.Treeview))
            before = tree.yview()[0]
            entry.event_generate('<MouseWheel>', delta=-120)
            app.update()
            self.assertGreater(tree.yview()[0], before)
            self.assertEqual(entry.get(), '')
        finally:
            dialog.destroy()

    def test_popup_close_button_geometry_and_states_in_every_theme(self):
        app = self.app
        for theme in THEMES:
            with self.subTest(theme=theme):
                app._use_theme(theme)
                dialog = tk.Toplevel(app)
                dialog.withdraw()
                background = app._dropdown_palette['SURFACE']
                dialog.configure(bg=background)
                present_popup(dialog, app)
                try:
                    app.update()
                    header = dialog._popup_header
                    close = header.winfo_children()[0]
                    self.assertEqual((close.winfo_y(), close.winfo_width(), close.winfo_height()),
                                     (0, 32, 32))
                    self.assertEqual(close.winfo_x() + close.winfo_width(), header.winfo_width())
                    photo = close._close_image
                    for y in range(16):
                        for x in range(16):
                            self.assertEqual(photo.transparency_get(x, y),
                                             photo.transparency_get(15 - x, 15 - y))
                    close.event_generate('<Enter>', x=10, y=10)
                    hover = close.cget('bg')
                    self.assertNotEqual(hover, background)
                    close.event_generate('<ButtonPress-1>', x=10, y=10)
                    self.assertGreater(sum(close.winfo_rgb(hover)), sum(close.winfo_rgb(close.cget('bg'))))
                    close.event_generate('<Leave>', x=-1, y=-1)
                    close.event_generate('<ButtonRelease-1>', x=-1, y=-1)
                    self.assertEqual(close.cget('bg'), background)
                finally:
                    dialog.destroy()
