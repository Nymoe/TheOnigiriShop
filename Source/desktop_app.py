"""The Onigiri Shop desktop UI. Uses the existing, shared application services.

Launch from the project folder: python Source/desktop_app.py
Checkout records payments received outside the application.
"""
from __future__ import annotations

from datetime import datetime, date
from dataclasses import asdict, dataclass, field
from contextlib import redirect_stdout
from functools import wraps
from io import StringIO
from pathlib import Path
from time import perf_counter
import sqlite3
import sys
from statistics import mean
import tkinter as tk
from tkinter import ttk, messagebox, font as tkfont

from desktop_widgets import AutoScrollbar, SmoothCombobox, bind_view_wheel, scroll_if_needed, display_datetime, EST, title_label, hover_button, button_colors, table_hover, rounded_scroll, darken_color, modern_controls, selection_action, password_entry, RoundedFrame, RoundedControls, SidebarNavigation
from user_identity_service import role_id, user_id_for_role
from inventory_db import DEFAULT_DB
from inventory_service import InventoryService, InventoryError, NO_PAYMENT_DUE, PAYMENT_METHODS, _ident
from profile_service import ProfileService, ProfileError
from user_management_service import UserManagementService
from loyalty_service import LoyaltyService, LoyaltyError, AccountNotFoundError
from desktop_details_service import DetailService
from desktop_demo_service import load_complete_demo
from demo_tools import (backup_database, reset_database, restore_database, list_backups,
                        populate_trend_history, populate_accounting_activity, populate_payroll_activity)
from accounting_service import AccountingLedger, AccountingTransaction
from feedback_service import FeedbackService
from payroll_service import PayrollService
from trend_prediction_service import (BusinessData, IngredientData, TrendPrediction,
                                      display_graph, ingredient_calendar_rate)
from sample_users import load_sample_users
from appearance_preferences import ThemePreferences, THEMES, DEFAULT_THEME
from application_paths import asset_path
from desktop_preferences import DesktopPreferences
from desktop_accessibility import Accessibility, accessible_palette

# The palette is selected at runtime; services and data remain unchanged.
def set_palette(name: str) -> None:
    global INK, DARK, ACCENT, LIGHT, SURFACE, MUTED, BORDER, MINT, RED
    global SECONDARY, ENTRY, HEADING, SELECTED, SIDE_TEXT, SIDE_MUTED
    global SIDE_ACCENT, SIDE_HOVER, SIDE_BUTTON, SIDE_DIVIDER
    palette = THEMES[name]
    for key, value in palette.items():
        globals()[key] = value


set_palette(DEFAULT_THEME)

FONT = 'Segoe UI'
PAGE_INSET = 20
ACTION_GAP = 8
SUMMARY_GAP = 12


def action_columns(width):
    return 1 if width < 470 else 2 if width < 800 else 3


def database_path() -> Path:
    """Both source interfaces use the project's Data/btm495.db."""
    return DEFAULT_DB


def requires_role(*roles):
    """Check the current database account before opening a protected action."""
    def decorate(method):
        @wraps(method)
        def checked(self, *args, **kwargs):
            if self._authorize(roles):
                previous=getattr(self, '_action_roles', ())
                self._action_roles=roles
                try:
                    return method(self, *args, **kwargs)
                finally:
                    self._action_roles=previous
            return None
        return checked
    return decorate


def resource(name: str) -> Path:
    return asset_path(name)


def money(value) -> str:
    return f'${float(value or 0):,.2f}'


def popup_dimensions(parent, desired_width: int, desired_height: int,
                     *, margin: int = 28) -> tuple[int, int]:
    """Fit a dialog inside the visible display, including small laptop screens."""
    screen_w = max(320, parent.winfo_screenwidth())
    screen_h = max(280, parent.winfo_screenheight())
    return (max(260, min(desired_width, screen_w - margin * 2)),
            max(240, min(desired_height, screen_h - margin * 2)))


def center_popup(window, parent, width: int, height: int) -> None:
    window._popup_size=(width,height)
    """Position with screen bounds to avoid off-screen dialog edges."""
    parent.update_idletasks()
    screen_w = max(width, window.winfo_screenwidth())
    screen_h = max(height, window.winfo_screenheight())
    x = parent.winfo_rootx() + (parent.winfo_width() - width) // 2
    y = parent.winfo_rooty() + (parent.winfo_height() - height) // 2
    x = max(0, min(x, screen_w - width))
    y = max(0, min(y, screen_h - height))
    window.geometry(f'{width}x{height}+{x}+{y}')


def popup_exists(window):
    try:return bool(window.winfo_exists())
    except tk.TclError:return False


def mount_popup_header(window):
    """Use the dialog surface for the title bar and retain its close protocol."""
    if hasattr(window,'_popup_header'):return
    background=window.cget('bg')
    header=tk.Frame(window,bg=background,height=32)
    window._popup_header=header
    header.pack_propagate(False)
    first=next(iter(window.pack_slaves()),None)
    header.pack(fill='x',**({'before':first} if first else {}))

    def close():
        handler=window.protocol('WM_DELETE_WINDOW')
        if handler:window.tk.call(handler)
        else:window.destroy()

    rgb=tuple(value//257 for value in window.winfo_rgb(background))
    dark=sum(rgb)<384
    def shade(amount):
        endpoint=255 if dark else 0
        return '#'+''.join(f'{round(channel+(endpoint-channel)*amount):02x}' for channel in rgb)
    hover=shade(.15 if dark else .08)
    pressed=shade(.07 if dark else .19)
    icon=tk.PhotoImage(master=header,width=16,height=16)
    for i in range(3,12):
        icon.put(INK,to=(i,i,i+2,i+2))
        icon.put(INK,to=(14-i,i,16-i,i+2))
    button=tk.Button(header,image=icon,command=close,bg=background,
                     activebackground=hover,relief='flat',overrelief='flat',
                     bd=0,padx=0,pady=0,highlightthickness=0)
    button._round_radius=1
    button._close_image=icon
    button.accessible_name='Close window'
    button.place(relx=1,y=0,anchor='ne',width=32,relheight=1)
    def paint(color):
        button.configure(bg=color,activebackground=color)

    def release(event):
        inside=0<=event.x<button.winfo_width() and 0<=event.y<button.winfo_height()
        paint(hover if inside else background)

    button.bind('<Enter>',lambda _:paint(hover),add='+')
    button.bind('<Leave>',lambda _:paint(background),add='+')
    button.bind('<ButtonPress-1>',lambda _:paint(pressed),add='+')
    button.bind('<ButtonRelease-1>',release,add='+')
    button.bind('<Return>',lambda _:(close(),'break')[1])
    def start(event):
        header._drag=(event.x_root-window.winfo_x(),event.y_root-window.winfo_y())
    def drag(event):
        x,y=header._drag
        window.geometry(f'{event.x_root-x:+d}{event.y_root-y:+d}')
    header.bind('<ButtonPress-1>',start)
    header.bind('<B1-Motion>',drag)


def hide_native_popup_caption(window):
    import ctypes
    from ctypes import wintypes
    user32=ctypes.WinDLL('user32')
    user32.GetParent.argtypes=[wintypes.HWND]
    user32.GetParent.restype=wintypes.HWND
    user32.GetWindowLongW.argtypes=[wintypes.HWND,ctypes.c_int]
    user32.SetWindowLongW.argtypes=[wintypes.HWND,ctypes.c_int,ctypes.c_long]
    user32.SetWindowPos.argtypes=[wintypes.HWND,wintypes.HWND,ctypes.c_int,ctypes.c_int,
                                 ctypes.c_int,ctypes.c_int,wintypes.UINT]
    user32.GetClientRect.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.RECT)]
    hwnd=user32.GetParent(window.winfo_id())
    before=wintypes.RECT()
    user32.GetClientRect(hwnd,ctypes.byref(before))
    style=user32.GetWindowLongW(hwnd,-16)
    user32.SetWindowLongW(hwnd,-16,style & ~0x00C00000)  # WS_CAPTION

    # Extend the client area into the visible top resize frame so the close
    # button can meet the top edge. Keep the one-pixel window border.
    comctl32=ctypes.WinDLL('comctl32')
    subclass_type=ctypes.WINFUNCTYPE(ctypes.c_ssize_t,wintypes.HWND,wintypes.UINT,
                                    wintypes.WPARAM,wintypes.LPARAM,ctypes.c_size_t,ctypes.c_size_t)
    comctl32.SetWindowSubclass.argtypes=[wintypes.HWND,subclass_type,ctypes.c_size_t,ctypes.c_size_t]
    comctl32.RemoveWindowSubclass.argtypes=[wintypes.HWND,subclass_type,ctypes.c_size_t]
    comctl32.DefSubclassProc.argtypes=[wintypes.HWND,wintypes.UINT,wintypes.WPARAM,wintypes.LPARAM]
    comctl32.DefSubclassProc.restype=ctypes.c_ssize_t

    @subclass_type
    def popup_frame(handle,message,wparam,lparam,subclass_id,_data):
        if message==0x0083:  # WM_NCCALCSIZE
            bounds=ctypes.cast(lparam,ctypes.POINTER(wintypes.RECT)).contents
            top=bounds.top
            result=comctl32.DefSubclassProc(handle,message,wparam,lparam)
            bounds.top=min(bounds.top,top+1)
            return result
        if message==0x0082:  # WM_NCDESTROY
            comctl32.RemoveWindowSubclass(handle,popup_frame,subclass_id)
        result=comctl32.DefSubclassProc(handle,message,wparam,lparam)
        if message==0x0084 and result==1:  # WM_NCHITTEST, HTCLIENT
            x=ctypes.c_short(lparam & 0xffff).value
            y=ctypes.c_short((lparam >> 16) & 0xffff).value
            rect=wintypes.RECT()
            user32.GetWindowRect(handle,ctypes.byref(rect))
            if rect.top<=y<rect.top+7 and x<rect.right-40:
                return 12  # HTTOP
        return result

    if comctl32.SetWindowSubclass(hwnd,popup_frame,1,0):
        window._popup_frame_callback=popup_frame
    user32.SetWindowPos(hwnd,None,0,0,0,0,0x37)  # FRAMECHANGED, keep placement
    # Removing the caption increases the client area. Preserve the content
    # dimensions already settled for the first map, including on high DPI.
    client=wintypes.RECT();outer=wintypes.RECT()
    user32.GetClientRect(hwnd,ctypes.byref(client))
    user32.GetWindowRect(hwnd,ctypes.byref(outer))
    width=outer.right-outer.left+before.right-client.right
    height=outer.bottom-outer.top+before.bottom-client.bottom
    user32.SetWindowPos(hwnd,None,0,0,width,height,0x16)  # Keep position and Z order


def present_popup(window,parent):
    """Map only after fonts, requested sizes and final placement are settled."""
    mount_popup_header(window)
    if sys.platform!='win32':window.overrideredirect(True)
    accessibility=getattr(parent._root(),'accessibility',None)
    if accessibility:accessibility.apply()
    window.update_idletasks()
    if hasattr(window,'_popup_size'):
        width,height=window._popup_size
        width,height=popup_dimensions(parent,width,height+window._popup_header.winfo_reqheight())
    else:
        width,height=popup_dimensions(parent,max(400,window.winfo_reqwidth()),max(300,window.winfo_reqheight()))
    center_popup(window,parent,width,height)
    # Canvas window items receive their final geometry only when drawn, not
    # while withdrawn. Complete that native draw invisibly before revealing
    # the window; retain native parents, scrolling and widget APIs.
    opacity=window.attributes('-alpha')
    window.attributes('-alpha',0)
    try:
        window.deiconify()
        # A transient of a withdrawn/minimized parent cannot become visible.
        # Keep programmatic/background dialogs usable without waiting forever.
        if parent.winfo_toplevel().winfo_viewable():window.wait_visibility()
        if sys.platform=='win32' and popup_exists(window):hide_native_popup_caption(window)
        window.update()
    except tk.TclError:
        if popup_exists(window):raise
    finally:
        if popup_exists(window):window.attributes('-alpha',opacity)


def numeric_column(key: str, rows) -> bool:
    """Identify numeric values independently of their centered presentation."""
    lowered = key.casefold()
    if lowered.endswith('id') or any(term in lowered for term in (
            'amount', 'total', 'price', 'cost', 'quantity', 'balance',
            'points', 'rate', 'hours', 'count', 'revenue', 'rating', 'employees')):
        return True
    values = [r.get(key) for r in rows if r.get(key) not in (None, '', '—')]
    if not values:
        return False
    if any(isinstance(v, bool) for v in values):
        return False
    try:
        for value in values:
            float(str(value).strip().replace('$', '').replace(',', ''))
        return True
    except (TypeError, ValueError):
        return False


def format_table_value(key: str, value) -> str:
    """Display monetary columns with consistent cents for easy comparison.

    This changes presentation only; raw amounts remain unchanged in the
    database and are still used for numeric sorting and calculations.
    """
    if value is None:
        return ''
    raw = str(value)
    if key=='dateOfBirth':return raw
    if key=='date' and raw.endswith(' (Time Not Recorded)'):
        return str(display_datetime(raw[:10])).split(' ',1)[0]+' (Time Not Recorded)'
    if key in ('isActive','affordable'):return 'Yes' if value in (True,1,'1') else 'No'
    if raw=='Inactive':return 'Inactive'
    if any(part in key.lower() for part in ('date','createdat','updatedat','resolvedat','loadedat','performedat','recordedat')):
        return str(display_datetime(value,utc=key in ('createdAt','updatedAt','resolvedAt','loadedAt','performedAt')))
    label = key.casefold()
    if ('point' not in label and not label.endswith('id') and
        any(part in label for part in ('amount', 'price', 'revenue', 'expense',
                                      'discount', 'grosspay', 'netpay', 'hourlyrate',
                                      'totalcost'))):
        try:
            return f'{float(value):.2f}'
        except (TypeError, ValueError, OverflowError):
            pass
    return raw


def allocate_table_widths(preferred: list[int], viewport: int) -> list[int]:
    """Fill a wide table viewport without crushing columns on narrow displays.

    Keep the preferred widths and horizontal scroll when the table is narrower
    than its content. When there is extra space, distribute it across every
    heading/data column so the last header reaches the right of the table.
    """
    if not preferred:return []
    minimum=max(110,min(220,max(preferred)))
    total=max(int(viewport),minimum*len(preferred))
    width,extra=divmod(total,len(preferred))
    return [width+(i<extra) for i in range(len(preferred))]



def size_table_columns(tree: ttk.Treeview, preferred: dict[str, int], width: int) -> None:
    """Align headers to a full-width responsive grid; keep horizontal scroll."""
    keys = list(tree['columns'])
    # Leave a small border allowance to avoid a spurious horizontal scroll bar.
    widths = allocate_table_widths([preferred[k] for k in keys], max(0, width - 3))
    for key, size in zip(keys, widths):
        tree.column(key, width=size, stretch=False)


def preferred_table_widths(rows, cols) -> dict[str, int]:
    """Use actual font measurements so headings fit without magic char counts."""
    regular = tkfont.Font(family=FONT, size=10)
    bold = tkfont.Font(family=FONT, size=10, weight='bold')
    widths = {}
    for key, title in cols:
        heading_width = bold.measure(str(title)) + 32
        widest_value = max((regular.measure(str(row.get(key) if row.get(key) is not None else ''))
                            for row in rows), default=0) + 26
        widths[key] = max(95, min(370, heading_width))
    return widths


class InputDialog(tk.Toplevel):
    """Responsive modal form: editable fields scroll; Save/Cancel remain visible."""
    def __init__(self, parent, title, fields, help_text='', confirm='Save', batch=None, focus=None):
        super().__init__(parent)
        self.withdraw()
        self.result = None
        self.batch = batch
        self.staged = []
        self.title(title_label(title))
        self.configure(bg=SURFACE)
        self.transient(parent)
        self._vars = {}
        self._password_fields = set()
        width, height = popup_dimensions(parent, 600, 240 + 84 * len(fields))
        self.geometry(f'{width}x{height}')
        self.minsize(min(width, 340), min(height, 270))
        self.resizable(True, True)

        head = tk.Frame(self, bg=SURFACE, padx=18, pady=12)
        head.pack(fill='x')
        tk.Label(head, text=title, fg=INK, bg=SURFACE,
                 font=(FONT, 17, 'bold'), justify='center',
                 wraplength=width-55).pack(fill='x')
        if help_text:
            help_label = tk.Label(head, text=help_text, fg=MUTED, bg=SURFACE,
                    font=(FONT, 10), justify='center', wraplength=width-55)
            help_label.pack(fill='x', pady=(8,0))
            head.bind('<Configure>', lambda e:help_label.configure(wraplength=max(150,e.width-40)))

        holder = tk.Frame(self, bg=SURFACE)
        holder.pack(fill='both', expand=True, padx=16)
        canvas = tk.Canvas(holder, bg=SURFACE, highlightthickness=0)
        scrollbar = AutoScrollbar(holder, orient='vertical', command=canvas.yview)
        inside = tk.Frame(canvas, bg=SURFACE, padx=12, pady=8)
        inside_id = canvas.create_window((0,0), window=inside, anchor='nw')
        inside.bind('<Configure>', lambda _e:canvas.configure(scrollregion=canvas.bbox('all')))
        canvas.bind('<Configure>', lambda e:canvas.itemconfigure(inside_id,width=e.width))
        canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side='right', fill='y')
        canvas.pack(side='left', fill='both', expand=True)
        first = None
        self.controls = {}
        for field in fields:
            key, label, default, kind, *options = field
            tk.Label(inside,text=title_label(label),bg=SURFACE,fg=INK,
                 font=(FONT,10,'bold'),justify='center').pack(fill='x',pady=(10,4))
            var=tk.StringVar(value=str(default) if default is not None else '')
            if kind == 'choice':
                labels={title_label(v):str(v) for v in options[0]}
                shown=tk.StringVar(value=title_label(default))
                shown.trace_add('write',lambda *_,v=var,s=shown,m=labels:v.set(m.get(s.get(),s.get())))
                control=SmoothCombobox(inside,textvariable=shown,values=list(labels),state='readonly')
            elif kind == 'password':
                control=password_entry(inside,var,bg=ENTRY,fg=INK)
            else:
                control=ttk.Entry(inside,textvariable=var,justify='center',
                                  font='ShopDropdownFont',style='Search.TEntry')
            control.pack(fill='x',padx=4)
            (control.entry if kind=='password' else control).accessible_name=title_label(label)
            control.bind('<FocusIn>',lambda e:e.widget.icursor('end'),add='+')
            if first is None:first=control
            self.controls[key]=control
            self._vars[key]=var
            if kind == 'password':
                self._password_fields.add(key)

        footer=tk.Frame(self,bg=SURFACE,padx=18,pady=13)
        footer.pack(fill='x', side='bottom', before=holder)  # Reserve button space before scroll area
        footer.columnconfigure(tuple(range(3 if batch else 2)),weight=1,uniform='form')
        action_button(footer,'Cancel',self.destroy,primary=False).grid(row=0,column=0,sticky='ew',padx=(0,5))
        if batch:
            action_button(footer,'Add',self._add_batch,primary=False).grid(row=0,column=1,sticky='ew',padx=5)
            self.batch_label=tk.Label(inside,text='No employees added yet.',bg=SURFACE,fg=MUTED,wraplength=450)
            self.batch_label.pack(fill='x',pady=10)
        action_button(footer,confirm,self._submit).grid(row=0,column=2 if batch else 1,sticky='ew',padx=(5,0))
        bind_view_wheel(canvas, holder)
        self.bind('<Escape>',lambda _e:self.destroy())
        self.bind('<Return>',lambda _e:self._submit())
        if hasattr(parent,'accessibility'):parent.accessibility.apply()
        self.update_idletasks()
        # Display as many fields as the monitor can show without scrolling.
        # For longer forms, keep the footer visible and scroll the middle.
        ideal = head.winfo_reqheight() + inside.winfo_reqheight() + footer.winfo_reqheight() + 40
        width, height = popup_dimensions(parent, width, max(300, ideal))
        center_popup(self, parent, width, height)
        present_popup(self,parent)
        if not popup_exists(self):return
        self.grab_set()
        first=self.controls.get(focus,first)
        if first:
            first.focus_set()
            if hasattr(first,'icursor'):first.icursor('end')
        parent.wait_window(self)

    def _submit(self):
        if self.batch:
            if self._vars['hours'].get().strip() and not self._add_batch():return
            if not self.staged:
                messagebox.showinfo('No hours added','Add at least one employee before saving.',parent=self);return
            self.result=list(self.staged)
            self.destroy()
            return
        self.result={key:var.get() if key in self._password_fields else var.get().strip()
                     for key,var in self._vars.items()}
        self.destroy()

    def _add_batch(self):
        values={key:var.get().strip() for key,var in self._vars.items()}
        try:
            self.batch(values)
            if any(row['employee']==values['employee'] for row in self.staged):
                raise ValueError('This employee is already added. Cancel and restart to change the staged hours.')
        except ValueError as exc:
            messagebox.showerror('Invalid hours',str(exc),parent=self);return False
        self.staged.append(values)
        self.batch_label.config(text='\n'.join(f"{r['employee']} | {r['hours']} regular / {r['overtime']} overtime" for r in self.staged))
        self._vars['hours'].set('');self._vars['overtime'].set('0')
        return True

def action_button(parent, text, command, primary=True, small=False, danger=False):
    bg = (RED if danger else ACCENT) if primary else SECONDARY
    fg = 'white' if primary else INK
    btn = tk.Button(parent, text=title_label(text), command=command, bg=bg, fg=fg,
                    activebackground=DARK if primary else BORDER,
                    activeforeground='white' if primary else INK,
                    font=(FONT, 10 if small else 11, 'bold'), bd=0,
                    padx=16 if small else 21, pady=8 if small else 11,
                    cursor='hand2', relief='flat', highlightthickness=0)
    hover_button(btn)
    return btn


def card(parent, padding=20):
    frame = RoundedFrame(parent, bg=SURFACE, highlightbackground=BORDER, highlightthickness=1,
                     padx=padding, pady=padding)
    return frame


class OrderComposer(tk.Toplevel):
    """POS-style cart editor for recipes; returning a validated recipe-ID -> quantity map."""
    def __init__(self, parent, recipes):
        super().__init__(parent)
        self.withdraw()
        self.result = None
        self.title('New customer order | The Onigiri Shop')
        self.configure(bg=LIGHT)
        width, height = popup_dimensions(parent, 760, 720)
        self.geometry(f'{width}x{height}')
        self.minsize(min(width, 400), min(height, 370))
        self.transient(parent)
        box=tk.Frame(self,bg=LIGHT,padx=27,pady=23)
        box.pack(fill='both',expand=True)
        tk.Label(box,text='Build a new order',bg=LIGHT,fg=INK,font=(FONT,22,'bold'),justify='center').pack(fill='x')
        tk.Label(box,text='Choose a quantity for each recipe. Inventory is deducted only when the order is completed.',
                 bg=LIGHT,fg=MUTED,wraplength=560,justify='center').pack(fill='x',pady=(5,18))
        catalog_filters=tk.Frame(box,bg=LIGHT)
        catalog_filters.pack(fill='x',pady=(0,10))
        tk.Label(catalog_filters,text='Find a recipe',bg=LIGHT,fg=INK,
                 font=(FONT,10,'bold')).grid(row=0,column=0,sticky='ew',padx=4)
        tk.Label(catalog_filters,text='Sort menu',bg=LIGHT,fg=INK,
                 font=(FONT,10,'bold')).grid(row=0,column=1,sticky='ew',padx=4)
        self.recipe_search=tk.StringVar()
        self.recipe_sort=tk.StringVar(value='Name A–Z')
        ttk.Entry(catalog_filters,textvariable=self.recipe_search,justify='center',
                 font='ShopDropdownFont',style='Search.TEntry').grid(row=1,column=0,sticky='nsew',padx=4)
        SmoothCombobox(catalog_filters,values=['Name A–Z','Name Z–A','Price: Low To High','Price: High To Low'],
                     textvariable=self.recipe_sort,state='readonly').grid(row=1,column=1,sticky='ew',padx=4)
        catalog_filters.columnconfigure((0,1),weight=1)
        outer=RoundedFrame(box,bg=SURFACE,highlightbackground=BORDER,highlightthickness=1)
        outer.pack(fill='both',expand=True)
        canvas=tk.Canvas(outer,bg=SURFACE,highlightthickness=0)
        sb=AutoScrollbar(outer,orient='vertical',command=canvas.yview)
        content=tk.Frame(canvas,bg=SURFACE)
        content.bind('<Configure>',lambda _:canvas.configure(scrollregion=canvas.bbox('all')))
        content_id=canvas.create_window((0,0),window=content,anchor='nw')
        canvas.bind('<Configure>',lambda e:canvas.itemconfigure(content_id,width=e.width))
        canvas.configure(yscrollcommand=sb.set)
        sb.pack(side='right',fill='y')
        canvas.pack(side='left',fill='both',expand=True)
        self.quantities={}
        self.recipe_rows={}
        self.recipes=recipes
        for item in recipes:
            row=tk.Frame(content,bg=SURFACE,padx=19,pady=13)
            row.pack(fill='x')
            self.recipe_rows[item['recipeID']]=row
            row.columnconfigure(1,weight=1)
            tk.Label(row,image=parent.catalog_photo(item['name'],fallback='recipe'),bg=SURFACE).grid(
                row=0,column=0,rowspan=2,padx=(0,12))
            tk.Label(row,text=item['name'],bg=SURFACE,fg=INK,
                     font=(FONT,12,'bold'),wraplength=240).grid(row=0,column=1,sticky='sew')
            tk.Label(row,text=money(item['price']),bg=SURFACE,fg=MUTED,
                     font=(FONT,10)).grid(row=1,column=1,sticky='new')
            var=tk.StringVar(value='0')
            self.quantities[item['recipeID']]=var
            var.trace_add('write',lambda *_:self.update_total())
            spin=tk.Spinbox(row,from_=0,to=99,textvariable=var,width=5,justify='center',
                           font=(FONT,12),relief='flat',bd=0,bg=ENTRY,fg=INK,
                           buttonbackground=SECONDARY,insertbackground=INK,
                           highlightthickness=2,highlightbackground=BORDER,highlightcolor=ACCENT)
            spin.grid(row=0,column=2,rowspan=2,padx=(8,0))
            spin.bind('<FocusIn>',lambda e:e.widget.icursor('end'),add='+')
        bind_view_wheel(canvas, canvas, sb)
        self.recipe_search.trace_add('write',lambda *_:self.filter_recipes())
        self.recipe_sort.trace_add('write',lambda *_:self.filter_recipes())
        bar=tk.Frame(box,bg=LIGHT)
        bar.pack(side='bottom',fill='x',pady=(10,0),before=outer)  # Reserve space below the recipe list
        self.total=tk.Label(bar,text='Total   $0.00',fg=INK,bg=LIGHT,
                            font=(FONT,16,'bold'),anchor='e')
        self.total.pack(fill='x',pady=(0,8))
        actions=tk.Frame(bar,bg=LIGHT)
        actions.pack(fill='x')
        actions.columnconfigure((0,1),weight=1,uniform='order')
        action_button(actions,'Cancel',self.destroy,primary=False).grid(row=0,column=0,sticky='ew',padx=(0,5))
        action_button(actions,'Create order',self.submit).grid(row=0,column=1,sticky='ew',padx=(5,0))
        self.bind('<Escape>',lambda _:self.destroy())
        self.filter_recipes()
        self.update_total()
        center_popup(self, parent, width, height)
        present_popup(self,parent)
        if not popup_exists(self):return
        self.grab_set()
        parent.wait_window(self)

    def filter_recipes(self):
        # Hide and order menu rows without resetting any quantities in the cart.
        term=self.recipe_search.get().strip().casefold()
        mode=self.recipe_sort.get().casefold()
        visible=[r for r in self.recipes if term in r['name'].casefold()]
        if mode=='name z–a':
            visible.sort(key=lambda r:r['name'].casefold(),reverse=True)
        elif mode=='price: low to high':
            visible.sort(key=lambda r:(float(r['price']),r['name'].casefold()))
        elif mode=='price: high to low':
            visible.sort(key=lambda r:(float(r['price']),r['name'].casefold()),reverse=True)
        else:
            visible.sort(key=lambda r:r['name'].casefold())
        for row in self.recipe_rows.values():row.pack_forget()
        for r in visible:self.recipe_rows[r['recipeID']].pack(fill='x')

    def update_total(self):
        if len(self.quantities) < len(self.recipes) or not hasattr(self,'total'):
            return
        total=0
        for r in self.recipes:
            raw=self.quantities[r['recipeID']].get()
            try:
                qty=int(raw)
                if qty < 0:raise ValueError()
                total+=qty*float(r['price'])
            except ValueError:
                self.total.config(text='Check quantities')
                return
        self.total.config(text=f'Total   {money(total)}')

    def submit(self):
        lines={}
        try:
            for key,var in self.quantities.items():
                raw=var.get().strip()
                if not raw.isdecimal():raise ValueError('Quantities must be nonnegative whole numbers.')
                amount=int(raw)
                if amount:lines[key]=amount
        except ValueError as exc:
            messagebox.showerror('Invalid quantity',str(exc),parent=self)
            return
        if not lines:
            messagebox.showwarning('Empty order','Select at least one recipe.',parent=self)
            return
        self.result=lines
        self.destroy()


@dataclass
class DesktopPage:
    body: tk.Frame
    revision: int | None
    controls: dict = field(default_factory=dict)
    scroll: float = 0.0
    prepared: bool = False


class PagePreparationDeferred(Exception):
    """A large table will be built when its page is opened."""


class OnigiriDesktop(tk.Tk):
    _page_controls = (
        'data_tree', 'table_controls', 'search_entry', 'empty_label', 'feedback_badge',
        'trend_buttons', 'trend_start', 'trend_end', 'trend_ingredient_choice',
        'trend_ingredient_controls', 'trend_generate_button', 'trend_results', 'trend_figure',
    )

    def __init__(self, db_path=None):
        if sys.platform=='win32':
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('TheOnigiriShop.Desktop')
        super().__init__()
        self._rounding=RoundedControls(self)
        self._page_cache: dict[str, DesktopPage] = {}
        self._active_view: DesktopPage | None = None
        self._page_reader = None
        self._page_file = None
        self._warm_after = None
        self._warm_pages = []
        self._warming_page = False
        self._warm_pointer = None
        self._success_message=''
        self._success_details=None
        self._success_detail_label='View Details'
        self.bind('<MouseWheel>',self._route_page_scroll,add='+')
        self.bind('<Button-4>',self._route_page_scroll,add='+')
        self.bind('<Button-5>',self._route_page_scroll,add='+')
        self.db_path = Path(db_path) if db_path is not None else database_path()
        self.svc = InventoryService(self.db_path)
        self.profile = ProfileService(self.db_path)
        self.users = UserManagementService(self.db_path)
        self.loyalty = LoyaltyService(self.db_path)
        self.accounting = AccountingLedger(self.db_path)
        self.payroll = PayrollService(self.db_path)
        self.feedback = FeedbackService(self.db_path)
        self.appearance = ThemePreferences(self.db_path)
        self.preferences = DesktopPreferences(self.db_path)
        self.theme_name = DEFAULT_THEME
        set_palette(self.theme_name)
        self.user = None
        self._login_accessibility={}
        self.accessibility=Accessibility(self)
        self.reduced_motion=False
        self.bind('<Control-comma>',lambda e:self.navigate('Settings') if self.user else self.accessibility_dialog())
        self.bind('<Control-1>',lambda e:self.navigate('Dashboard') if self.user else None)
        self.bind('<Control-f>',self.focus_search)
        for sequence in ('<ButtonPress>','<KeyPress>','<MouseWheel>'):
            self.bind(sequence,self._pause_page_preparation,add='+')
        self.bind('<Control-plus>',lambda e:self.zoom_text(1))
        self.bind('<Control-equal>',lambda e:self.zoom_text(1))
        self.bind('<Control-minus>',lambda e:self.zoom_text(-1))
        self.current_page = 'Dashboard'
        self.title('The Onigiri Shop | Restaurant Management')
        self.geometry('1230x800')
        self.minsize(760, 550)
        self.configure(bg=LIGHT)
        # Launch in true full-screen mode. F11 switches between full-screen and
        # a regular window; Escape always returns to a regular window.
        self.fullscreen = False
        self.bind('<F11>', self.toggle_fullscreen)
        self.bind('<Escape>', self.leave_fullscreen)
        self.protocol('WM_DELETE_WINDOW', self.exit_application)
        self._style()
        try:
            self.iconbitmap(default=str(resource('onigiri.ico')))
            self.iconbitmap(str(resource('onigiri.ico')))
        except (tk.TclError, OSError):
            pass
        if sys.platform == 'win32':
            from windows_icons import WindowsWindowIcons
            self._window_icons = WindowsWindowIcons(self, resource('onigiri.ico'))
        self.show_auth()
        self.set_fullscreen(True)

    def set_fullscreen(self, enabled: bool):
        """Show the application edge-to-edge on launch, with a windowed escape.

        Uses Tk's native full-screen flag on Windows, macOS and Linux. If the
        display server cannot enable it, maximize or resize to the screen.
        """
        enabled = bool(enabled)
        if enabled:
            # Explicitly size to the display as well: some Linux X servers have
            # no window manager to honor the full-screen attribute on their own.
            self.geometry(f'{self.winfo_screenwidth()}x{self.winfo_screenheight()}+0+0')
            try:
                self.attributes('-fullscreen', True)
            except tk.TclError:
                try:
                    self.state('zoomed')
                except tk.TclError:
                    self.geometry(f'{self.winfo_screenwidth()}x{self.winfo_screenheight()}+0+0')
        else:
            try:
                self.attributes('-fullscreen', False)
            except tk.TclError:
                pass
            self.state('normal')
            width = min(1230, max(640, self.winfo_screenwidth() - 100))
            height = min(800, max(480, self.winfo_screenheight() - 100))
            self.geometry(f'{width}x{height}')
        self.fullscreen = enabled

    def toggle_fullscreen(self, _event=None):
        self.set_fullscreen(not self.fullscreen)

    def leave_fullscreen(self, _event=None):
        if self.fullscreen:
            self.set_fullscreen(False)

    def exit_application(self):
        """Close the desktop UI cleanly, including from the initial screen."""
        self.destroy()

    def _use_theme(self, name: str) -> None:
        """Apply palette to newly-created widgets; never touch business records."""
        self.theme_name = name if name in THEMES else DEFAULT_THEME
        set_palette(self.theme_name)
        uid=self.user['userID'] if self.user else None
        self.accessibility.options=self.preferences.accessibility(uid)
        if uid and self._login_accessibility:
            self.accessibility.options.update(self._login_accessibility)
        self.reduced_motion=self.accessibility.options['reduced_motion']
        globals().update(accessible_palette(THEMES[self.theme_name],self.accessibility.options['contrast']))
        self.configure(bg=LIGHT)
        self._style()
        self.accessibility.queue()

    def choose_theme(self, name: str) -> None:
        """Change the current account's colour scheme from Settings only."""
        if not self.user:
            raise ValueError('Sign in and open Settings to change your colour scheme.')
        self.appearance.set(name, self.user['userID'])
        self._use_theme(name)
        self.show_page('Settings')
        self.show_success('Colour scheme saved.')

    def page_settings(self):
        self.section('Settings',
                     'Personalize your application. Preferences are saved to your account.')
        pane = card(self.body, 26)
        pane.pack(fill='x', pady=(0, 18))
        tk.Label(pane,text='Select your colour scheme',bg=SURFACE,fg=INK,
                 font=(FONT,15,'bold'),justify='center').pack(fill='x',pady=(0,14))
        choice = tk.StringVar(value=self.theme_name)
        picker = SmoothCombobox(pane,textvariable=choice,values=list(THEMES),
                              state='readonly',justify='left',font=(FONT,12))
        picker.pack(fill='x',pady=(0,14))
        action_button(pane,'Save colour scheme',lambda:self.choose_theme(choice.get())).pack(fill='x')
        action_button(pane,'Accessibility options',self.accessibility_dialog,primary=False).pack(fill='x',pady=(10,0))
        action_button(pane,'Reorder quick actions',self.reorder_quick_actions,primary=False).pack(fill='x',pady=(10,0))
        action_button(pane,'Read this page aloud',self.accessibility.read_page,primary=False).pack(fill='x',pady=(10,0))
        summary=tk.Label(pane,text='Classic · orange and cream  |  Sage · soft green  |  '
                 'Ocean · blue  |  Midnight · dark mode',
                 bg=SURFACE,fg=MUTED,justify='center',wraplength=350,
                 font=(FONT,10))
        summary.pack(fill='x',pady=(15,0))
        pane.bind('<Configure>',lambda e:summary.configure(
            wraplength=max(120,e.width-55)))
        note=tk.Label(self.body,text='This setting changes the interface only. '
                 'Your orders, points, profiles and accounting records remain unchanged.',
                 bg=LIGHT,fg=MUTED,justify='center',wraplength=350)
        note.pack(fill='x')
        note.bind('<Configure>',lambda e:note.configure(
            wraplength=max(120,e.width-45)),add='+')

    def focus_search(self,_event=None):
        target=getattr(self,'search_entry',None)
        if target and target.winfo_exists():target.focus_set();target.selection_range(0,'end')
        return 'break'

    def zoom_text(self,direction):
        sizes=[100,115,130,150]
        current=self.accessibility.options['text_size']
        value=sizes[max(0,min(len(sizes)-1,sizes.index(current)+direction))]
        self.save_accessibility({**self.accessibility.options,'text_size':value})
        return 'break'

    def save_accessibility(self,options):
        uid=self.user['userID'] if self.user else None
        self._login_accessibility={}
        self.preferences.save(uid,accessibility=options)
        self._use_theme(self.theme_name)
        if self.user:self.show_page(self.current_page)
        else:self.show_auth()
        self.show_success('Accessibility options saved.')

    def accessibility_dialog(self):
        win=tk.Toplevel(self);win.withdraw();win.title('Accessibility');win.configure(bg=SURFACE)
        win.transient(self)
        width,height=popup_dimensions(self,640,690);center_popup(win,self,width,height)
        tk.Label(win,text='Accessibility',bg=SURFACE,fg=INK,font=(FONT,17,'bold')).pack(fill='x',pady=12)
        holder=tk.Frame(win,bg=SURFACE);holder.pack(fill='both',expand=True)
        canvas=tk.Canvas(holder,bg=SURFACE,highlightthickness=0)
        scroll=AutoScrollbar(holder,orient='vertical',command=canvas.yview)
        pane=tk.Frame(canvas,bg=SURFACE)
        item=canvas.create_window((0,0),window=pane,anchor='nw')
        pane.bind('<Configure>',lambda e:canvas.configure(scrollregion=canvas.bbox('all')))
        canvas.bind('<Configure>',lambda e:canvas.itemconfigure(item,width=e.width))
        canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y');canvas.pack(side='left',fill='both',expand=True)
        options=self.accessibility.options
        vars={}
        for key,label,choices in [('text_size','Text Size',['100%','115%','130%','150%']),
                ('contrast','Colour / Contrast',['Standard','Colourblind Friendly','High Contrast']),
                ('cursor','Cursor',['Standard','Crosshair','Hand'])]:
            tk.Label(pane,text=label,bg=SURFACE,fg=INK).pack(fill='x',pady=(8,3))
            vars[key]=tk.StringVar(value=f"{options[key]}%" if key=='text_size' else options[key])
            SmoothCombobox(pane,textvariable=vars[key],values=choices,state='readonly').pack(fill='x',padx=20)
        for key,label in [('narration','Read Focused Controls Aloud (Windows)'),('reduced_motion','Reduce Animations')]:
            vars[key]=tk.BooleanVar(value=options[key])
            ttk.Checkbutton(pane,text=label,variable=vars[key],style='Shop.TCheckbutton',
                            takefocus=True).pack(anchor='center',pady=5)
        tools=tk.Frame(pane,bg=SURFACE);tools.pack(fill='x',padx=16,pady=8)
        for tool in ('Magnifier','Narrator','On-Screen Keyboard'):
            action_button(tools,tool,lambda t=tool:self.accessibility.open_tool(t),primary=False,small=True).pack(fill='x',pady=3)
        tk.Label(pane,text='Tab / Shift+Tab: move focus | Enter / Space: activate\n'
            'Ctrl+1: Dashboard | Ctrl+,: Settings | Ctrl+F: Search\n'
            'Ctrl++ / Ctrl+-: Text Size | Ctrl+Shift+R: Read Focus\n'
            'Ctrl+Shift+S: Stop Speech | F11: Full Screen | Esc: Windowed\n'
            'Passwords are excluded from speech. Click the eye to show or hide a password.',
            bg=SURFACE,fg=MUTED,justify='left',wraplength=width-40).pack(fill='x',padx=20,pady=8)
        bind_view_wheel(canvas, holder)
        def save():
            values={key:var.get() for key,var in vars.items()};values['text_size']=int(values['text_size'].rstrip('%'))
            win.destroy();self.save_accessibility(values)
        footer=tk.Frame(win,bg=SURFACE);footer.pack(side='bottom',fill='x',padx=20,pady=12,before=holder)
        footer.columnconfigure((0,1),weight=1,uniform='access')
        action_button(footer,'Cancel',win.destroy,primary=False).grid(row=0,column=0,sticky='ew',padx=3)
        action_button(footer,'Save',save).grid(row=0,column=1,sticky='ew',padx=3)
        present_popup(win,self)
        if popup_exists(win):win.grab_set()

    def quick_actions(self):
        defaults=[('My profile','My profile'),('Loyalty program','Loyalty')]
        if self.user['role']!='Customer':
            defaults += [('Browse recipes','Recipes'),('Manage inventory','Inventory'),('Customer orders','Orders')]
            if self.user['role']=='Owner':defaults += [('Accounting','Accounting'),('Payroll','Payroll')]
            defaults += [('Trends','Trends'),('Feedback','Feedback')]
        return self.preferences.quick_actions(self.user['userID'],defaults)

    def reorder_quick_actions(self):
        win=tk.Toplevel(self);win.withdraw();win.title('Reorder Quick Actions');win.configure(bg=SURFACE);win.transient(self)
        entries=self.quick_actions()
        tk.Label(win,text='Select An Action, Then Move It Up Or Down',bg=SURFACE,fg=INK).pack(fill='x',pady=12)
        area=tk.Frame(win,bg=SURFACE)
        area.pack(fill='both',expand=True,padx=15)
        # The end rows meet the rounded outer border.
        style=ttk.Style(win)
        style.configure('Quick.POS.Treeview',padding=1)
        listing=ttk.Treeview(area,show='tree',selectmode='browse',style='Quick.POS.Treeview',
                             height=max(1,len(entries)))
        listing._selection_meets_border=True
        listing.column('#0',width=365,minwidth=120)
        listing.pack(side='left',fill='both',expand=True)
        scroll=AutoScrollbar(area,orient='vertical',command=listing.yview)
        scroll.pack(side='right',fill='y')
        listing.tag_configure('hover',background=darken_color(SURFACE))
        table_hover(listing)
        listing.configure(yscrollcommand=rounded_scroll(listing,scroll))
        bind_view_wheel(listing, scroll)
        bold=tkfont.Font(root=win,family=FONT,size=round(10*self.accessibility.options['text_size']/100),
                         weight='bold')
        listing.tag_configure('quick_selected',font=bold)
        def emphasize(_event=None):
            selected=listing.selection()
            for row in listing.get_children():
                tags=tuple(tag for tag in listing.item(row,'tags') if tag!='quick_selected')
                desired=tags+('quick_selected',) if row in selected else tags
                if desired!=listing.item(row,'tags'):listing.item(row,tags=desired)
        listing.bind('<<TreeviewSelect>>',emphasize,add='+')
        def redraw(index=0):
            listing.delete(*listing.get_children())
            for label,_ in entries:listing.insert('','end',text=title_label(label))
            rows=listing.get_children()
            if rows:
                row=rows[index]
                listing.selection_set(row);listing.focus(row);listing.see(row)
                emphasize()
        def move(offset):
            selection=listing.selection()
            if not selection:return
            i=listing.index(selection[0]);j=max(0,min(len(entries)-1,i+offset))
            entries[i],entries[j]=entries[j],entries[i];redraw(j)
        def save():
            self.preferences.save(self.user['userID'],quick_actions=[page for _,page in entries]);win.destroy()
            self.show_success('Quick action order saved.')
        footer=tk.Frame(win,bg=SURFACE)
        footer.pack(fill='x',padx=15,pady=(10,10))
        for index,(label,command) in enumerate([
            ('Move Up',lambda:move(-1)),('Move Down',lambda:move(1)),('Save',save),('Cancel',win.destroy)
        ]):
            action_button(footer,label,command,primary=(label=='Save'),small=True).pack(
                fill='x',pady=(10 if index else 0,0))
        listing.bind('<Alt-Up>',lambda e:move(-1));listing.bind('<Alt-Down>',lambda e:move(1))
        redraw();present_popup(win,self)
        if popup_exists(win):win.grab_set();listing.focus_set()

    def _style(self):
        style = ttk.Style(self)
        if style.theme_use()!='clam':style.theme_use('clam')
        style.configure('POS.Treeview', font=(FONT, 10), rowheight=34, background=SURFACE,
                        fieldbackground=SURFACE, foreground=INK, borderwidth=0,
                        bordercolor=SURFACE,lightcolor=SURFACE,darkcolor=SURFACE,padding=(1,1,1,6))
        if 'Shop.Treeview.field' not in style.element_names():
            style.element_create('Shop.Treeview.field','from','default','background')
        style.layout('POS.Treeview',[('Shop.Treeview.field',{'sticky':'nswe','children':[
            ('Treeview.padding',{'sticky':'nswe','children':[('Treeview.treearea',{'sticky':'nswe'})]})]})])
        style.configure('POS.Treeview.Heading', font=(FONT, 10, 'bold'),
                        background=HEADING, foreground=INK, relief='flat', padding=8)
        style.map('POS.Treeview', background=[('selected', SELECTED)],
                  foreground=[('selected', INK)],bordercolor=[('!disabled',SURFACE)],
                  lightcolor=[('!disabled',SURFACE)],darkcolor=[('!disabled',SURFACE)])
        style.map('POS.Treeview.Heading',background=[('!disabled',HEADING)],foreground=[('!disabled',INK)])
        style.configure('TCombobox', padding=6, font=(FONT, 11),
                        fieldbackground=ENTRY, background=SECONDARY, foreground=INK,
                        selectbackground=ENTRY, selectforeground=INK)
        style.map('TCombobox', fieldbackground=[('readonly',ENTRY)],
                  foreground=[('readonly',INK)])
        modern_controls(self,{key:globals()[key] for key in THEMES[self.theme_name]})

    def clear(self):
        self._cancel_page_preparation()
        self._warm_pages.clear()
        self._cancel_page_request()
        self._cancel_nav_animation()
        self._shell_signature=None
        self._close_page_reader()
        self._page_cache.clear()
        self._active_view=None
        self._restore_page_controls({})
        if getattr(self,'_clock_after_id',None):
            self.after_cancel(self._clock_after_id)
            self._clock_after_id=None
        for child in self.winfo_children():
            child.destroy()
        self.__dict__.pop('body', None)

    def ask(self, title, fields, help_text='', confirm='Save', **options):
        dlg = InputDialog(self, title, fields, help_text, confirm, **options)
        return dlg.result

    def run_action(self, fn, *, refresh=True, success=None):
        self.clear_success()
        try:
            if not self._authorize(getattr(self, '_action_roles', ())):
                return None
            outcome = fn()
            if refresh and self.user:
                self.show_page(self.current_page)
            if success:
                self.show_success(success)
            return outcome
        except (ValueError, sqlite3.Error, OSError) as exc:
            self.clear_success()
            messagebox.showerror('Could not complete action', str(exc), parent=self)
            return None

    def _mount_notice(self,parent,*,mode='login',local=False):
        host=tk.Frame(parent,bg=LIGHT,height=100)
        host._notice_mode=mode;host._notice_base_height=100
        host.pack_propagate(False)
        if mode=='header':
            # Use the empty space beside the centred page heading. Compact
            # windows reserve this space at layout time, never when saving.
            spacer=tk.Frame(parent,bg=LIGHT,height=100)
            def position(_event=None):
                scale=self.accessibility.options['text_size']/100
                header=self.clock_label.master
                width=header.winfo_width()
                if width<=1:width=max(1,parent.winfo_width()-2*PAGE_INSET)
                cols=action_columns(width)
                first_column=max(1,(width-(cols-1)*ACTION_GAP)//cols)
                compact=width<round(1010*scale)
                spacer.configure(height=round(100*scale))
                if compact and not spacer.winfo_manager():
                    following=next((w for w in parent.winfo_children() if w not in (host,spacer,self.clock_label.master) and w.winfo_manager()=='pack'),None)
                    spacer.pack(fill='x',**({'before':following} if following else {}))
                elif not compact:spacer.pack_forget()
                y=self.clock_label.winfo_rooty()+self.clock_label.winfo_height()-parent.winfo_rooty()+6
                host.place(x=PAGE_INSET,y=y,width=first_column,height=round(100*scale))
                host.lift()
            host._position_notice=position
            parent.bind('<Configure>',position,add='+')
            self.clock_label.bind('<Configure>',position,add='+')
            self.clock_label.master.bind('<Configure>',position,add='+')
            position()
        else:host.pack(fill='x')
        if local:parent._notice_host=host
        else:self.notice_host=host
        def resize(_event=None):
            for bar in host.winfo_children():
                layout=getattr(bar,'_notice_layout',None)
                if layout:layout()
        host.bind('<Configure>',resize,add='+')
        if self._success_message and not local:
            self.show_success(self._success_message,details=self._success_details,detail_label=self._success_detail_label)
        return host

    def clear_success(self):
        self._cancel_notice_timer()
        self._success_message=''
        self._success_details=None
        hosts=[getattr(self,'notice_host',None)]+[getattr(win,'_notice_host',None) for win in self.winfo_children() if isinstance(win,tk.Toplevel)]
        for host in hosts:
            if host is not None and host.winfo_exists():
                for child in host.winfo_children():child.destroy()
                if not hasattr(host,'_notice_mode'):host.pack_forget()

    def show_success(self,message,*,details=None,detail_label='View Details',parent=None):
        """Show committed changes inline, including after a page/auth refresh."""
        self._cancel_notice_timer()
        self._success_message=str(message)
        self._success_details=details;self._success_detail_label=detail_label
        host=getattr(parent,'_notice_host',None) if parent is not None else getattr(self,'notice_host',None)
        if host is None or not host.winfo_exists():return
        if not host.winfo_manager():
            siblings=host.master.winfo_children()
            following=next((w for w in siblings[siblings.index(host)+1:] if w.winfo_manager()=='pack'),None)
            host.pack(fill='x',**({'before':following} if following is not None else {}))
        for child in host.winfo_children():child.destroy()
        dark=self.accessibility.options['contrast']=='High Contrast' or self.theme_name=='Midnight'
        background,foreground,border=('#173D2A','#E1F5E8','#5B9873') if dark else ('#E8F5ED','#185C34','#ACD6BA')
        bar=RoundedFrame(host,bg=background,highlightbackground=border,highlightthickness=1,padx=14,pady=10)
        self._notice_bar=bar
        bar.bind('<Destroy>',lambda e:self._cancel_notice_timer() if e.widget is bar and getattr(self,'_notice_bar',None) is bar else None,add='+')
        label=tk.Label(bar,text=self._success_message,bg=background,fg=foreground,
            font=(FONT,11),anchor='w',justify='left',wraplength=600)
        actions=tk.Frame(bar,bg=background)
        close=tk.Button(actions,text='Dismiss',command=self.clear_success,bg=background,fg=foreground,
            activebackground=background,activeforeground=foreground,bd=0,highlightthickness=0,font=(FONT,10,'bold'),cursor='hand2',padx=8,pady=4)
        close.pack(side='right',padx=(10,0))
        view=None
        if details:
            view=tk.Button(actions,text=detail_label,command=details,bg=background,fg=foreground,
                activebackground=background,activeforeground=foreground,bd=0,highlightthickness=0,font=(FONT,10,'bold'),cursor='hand2',padx=8,pady=4)
            view.pack(side='right',padx=(10,0))
        layout_state={'compact':None}
        def layout_notice(_event=None):
            scale=self.accessibility.options['text_size']/100
            available=max(1,host.winfo_width())
            header=getattr(host,'_notice_mode',None)=='header'
            width=available if header else max(1,available-40)
            compact=width<round(380*scale)
            if layout_state['compact']!=compact:
                label.pack_forget();actions.pack_forget()
                label.pack(side='top' if compact else 'left',fill='x',expand=True)
                actions.pack(side='bottom' if compact else 'right',padx=(0,0) if compact else (10,0))
                layout_state['compact']=compact
            text_width=max(40,width-30-(0 if compact else actions.winfo_reqwidth()+10))
            if int(label.cget('wraplength'))!=text_width:label.configure(wraplength=text_width)
            bar.place(x=0 if header else 20,y=4,width=width)
        bar._notice_layout=layout_notice
        bar.bind('<Configure>',layout_notice,add='+')
        layout_notice()
        self.accessibility.queue()
        if self.accessibility.options['narration']:self.accessibility.speak(self._success_message)
        self._notice_after=self.after(5000,lambda:self._fade_success(bar,background,foreground,border))

    def _cancel_notice_timer(self):
        pending=getattr(self,'_notice_after',None)
        if pending is not None:self.after_cancel(pending)
        self._notice_after=None

    def _fade_success(self,bar,background,foreground,border):
        self._notice_after=None
        if not bar.winfo_exists():return
        if self.reduced_motion:
            self.clear_success();return
        target=bar.master.cget('bg')
        started=perf_counter()
        def blend(color,progress):
            start=self.winfo_rgb(color);end=self.winfo_rgb(target)
            return '#'+''.join(f'{round((a+(b-a)*progress)/257):02x}' for a,b in zip(start,end))
        def step():
            self._notice_after=None
            if not bar.winfo_exists():return
            progress=min(1,(perf_counter()-started)/.3)
            if progress>=1:
                self.clear_success();return
            amount=progress*progress*(3-2*progress)
            bg=blend(background,amount);fg=blend(foreground,amount)
            bar.configure(bg=bg);bar._surface_border=blend(border,amount);bar._draw_surface()
            children=list(bar.winfo_children())
            for frame in tuple(children):
                if isinstance(frame,tk.Frame) and not getattr(frame,'_decoration',False):
                    frame.configure(bg=bg);children.extend(frame.winfo_children())
            for child in children:
                if isinstance(child,(tk.Label,tk.Button)):
                    child.configure(bg=bg,fg=fg)
                    if isinstance(child,tk.Button):child.configure(activebackground=bg,activeforeground=fg)
                    if isinstance(child,tk.Button):self._rounding.apply(child)
            self._notice_after=self.after(16,step)
        step()

    def _authorize(self, roles=()):
        """Revalidate the session even if an account changed while a form was open."""
        if not self.user:
            messagebox.showwarning('Sign in required', 'Please sign in first.', parent=self)
            return False
        try:
            live = self.svc._read('''SELECT name,username,role FROM "User"
                WHERE userID=? AND accountActive=1 AND passwordHash IS NOT NULL''',
                (self.user['userID'],))
        except (sqlite3.Error, OSError) as exc:
            messagebox.showerror('Session check failed', str(exc), parent=self)
            return False
        if not live:
            messagebox.showwarning('Session expired',
                'This account is no longer active. Please sign in again.', parent=self)
            self.show_auth()
            return False
        self.user.update(live[0])
        if roles and self.user['role'] not in roles:
            messagebox.showerror('Access denied',
                'This action is available to ' + ' or '.join(roles) + ' accounts only.', parent=self)
            return False
        # Recheck the role after a modal form, before its action runs.
        if not roles and self.current_page not in self.allowed_pages():
            messagebox.showerror('Access denied',
                'Your account no longer has access to this page.', parent=self)
            self.current_page='Dashboard'
            self.show_page('Dashboard')
            return False
        return True

    def show_auth(self):
        """Centered start screen; hide decorative panel when the window narrows."""
        self.clear_success()
        self.user = None
        self._login_accessibility={}
        # The welcome/login screen has no appearance controls and always uses Classic.
        # Each user-specific theme is applied after successful login.
        self._use_theme(DEFAULT_THEME)
        self.clear()
        background=tk.Frame(self,bg=LIGHT)
        background.pack(fill='both',expand=True)
        left=tk.Frame(background,bg=DARK,padx=30,pady=28)
        left.pack(side='left',fill='both',expand=True)
        tk.Label(left,text='●  THE ONIGIRI SHOP',bg=DARK,fg=SIDE_ACCENT,
                 font=(FONT,15,'bold'),justify='center').pack(fill='x',pady=(12,0))
        tk.Label(left,text='Fresh food.\nSmarter service.',bg=DARK,fg='white',
                 font=(FONT,32,'bold'),justify='center').pack(fill='x',expand=True)
        tk.Label(left,text='One workspace for the restaurant.\nOrders, loyalty, payroll, accounts, trends and feedback.',
                 bg=DARK,fg=SIDE_MUTED,font=(FONT,11),justify='center',wraplength=370).pack(fill='x')
        tk.Label(left,text='THE ONIGIRI SHOP  /  DESKTOP',bg=DARK,fg=SIDE_MUTED,
                 font=(FONT,9,'bold'),justify='center').pack(fill='x',pady=(25,0))
        right=tk.Frame(background,bg=LIGHT,padx=38)
        right.pack(side='right',fill='both',expand=True)
        form=tk.Frame(right,bg=LIGHT)
        form.place(relx=.5,rely=.5,anchor='center',relwidth=.98)
        self._mount_notice(form)
        tk.Label(form,text='Welcome back',bg=LIGHT,fg=INK,
                 font=(FONT,27,'bold'),justify='center').pack(fill='x')
        has_logins=self.svc.has_logins()
        caption=('Create your first Owner account to begin.' if not has_logins
                 else 'Sign in to your restaurant workspace.')
        subtitle=tk.Label(form,text=caption,bg=LIGHT,fg=MUTED,font=(FONT,11),
                          anchor='center',justify='center')
        subtitle.pack(fill='x',pady=(8,20))
        form.bind('<Configure>',lambda e:subtitle.configure(wraplength=max(120,e.width-18)))
        if not has_logins:
            action_button(form,'Set up Owner account',self.register_owner).pack(fill='x',pady=(3,12))
            tk.Label(form,text='Sample users are not loaded automatically.',bg=LIGHT,fg=MUTED,
                 font=(FONT,9),justify='center',wraplength=300).pack(fill='x')
        else:
            user_var,pass_var=tk.StringVar(),tk.StringVar()
            for label,var,hidden in [('Username',user_var,False),('Password',pass_var,True)]:
                tk.Label(form,text=label,bg=LIGHT,fg=INK,font=(FONT,10,'bold'),
                         justify='center').pack(fill='x',pady=(7,6))
                field=(password_entry(form,var,bg=SURFACE,fg=INK) if hidden else
                       ttk.Entry(form,textvariable=var,font='ShopDropdownFont',style='Search.TEntry',justify='center'))
                field.pack(fill='x')
                (field.entry if hidden else field).accessible_name=label
                if not hidden:field.focus_set()
            def login():
                try:
                    self.user=self.svc.login(user_var.get(),pass_var.get())
                    self._login_accessibility=self.preferences.get().get('accessibility',{}) and self.preferences.accessibility()
                    self._use_theme(self.appearance.get(self.user['userID']))
                    self.show_page('Dashboard')
                except InventoryError as exc:
                    messagebox.showerror('Login failed',str(exc),parent=self)
            action_button(form,'Log in  →',login).pack(fill='x',pady=(15,8))
            self.bind('<Return>',lambda _e:login())
        action_button(form,'Exit Application',self.exit_application,primary=False).pack(fill='x',pady=(14,0))
        action_button(form,'Accessibility',self.accessibility_dialog,primary=False,small=True).pack(fill='x',pady=(8,0))
        tk.Label(form,text='F11: full screen  ·  Esc: windowed mode',bg=LIGHT,fg=MUTED,
                 font=(FONT,9),justify='center').pack(fill='x',pady=(10,0))
        def resize_auth(event):
            if event.widget is not background:return
            compact=event.width<1130
            if compact and left.winfo_manager():
                left.pack_forget()
            elif not compact and not left.winfo_manager():
                left.pack(side='left',fill='both',expand=True,before=right)
            right.configure(padx=24 if compact else 38)
        background.bind('<Configure>',resize_auth)

    def register_owner(self):
        self._register_new_user('Owner')

    def _register_new_user(self, role):
        if role != 'Owner':
            messagebox.showerror('Unavailable', 'An Owner or staff member must create Customer accounts.', parent=self)
            return
        if role == 'Owner' and self.svc.has_logins():
            messagebox.showerror('Unavailable', 'Owner setup is for the first account only.')
            return
        fields = [('name','Full name','','text'),('username','Username','','text'),
                  ('password','Password (at least 8 characters)','','password'),
                  ('email','Email address (optional)','','text'),
                  ('phone','Phone number (optional)','','text'),
                  ('dob','Date of birth (YYYY-MM-DD, optional)','','text')]
        result = self.ask(f'Create {role} account', fields, confirm='Create account')
        if result is None:
            return
        def submit():
            user_id = self.svc.create_user(result['name'], result['username'], result['password'],
                role, email=result['email'] or None, phone_number=result['phone'] or None,
                date_of_birth=result['dob'] or None)
            self.show_auth()
            self.show_success(f'Your {role} account is ready (user #{user_id}). Please log in.')
        try:
            submit()
        except (ValueError, sqlite3.Error, OSError) as exc:
            messagebox.showerror('Could not create account', str(exc), parent=self)

    def _cancel_page_request(self):
        pending=getattr(self,'_page_after',None)
        if pending is not None:self.after_cancel(pending)
        self._page_after=None

    def navigate(self,page):
        """Respond to navigation immediately, before running page queries."""
        self._pause_page_preparation()
        self._cancel_page_request()
        if not self.user or not getattr(self,'_shell_signature',None):
            return self.show_page(page)
        if page not in self.allowed_pages():return
        view=self._page_cache.get(page)
        ready=view is not None and view.revision is not None and view.revision==self._page_revision()
        self._select_footer(page)

        def load():
            self._page_after=None
            self.show_page(page,animate=False)

        def queue_load():
            self._page_after=self.after_idle(load)

        if ready:
            self._animate_navigation(page)
            queue_load()
        else:
            def after_slide():
                # Give the highlight a paint cycle before a cold page query.
                self._page_after=self.after_idle(queue_load)
            self._animate_navigation(page,on_finished=after_slide)

    def show_page(self, page, *, animate=True):
        self._cancel_page_request()
        if animate:self._cancel_nav_animation()
        if not self.user:
            self.show_auth()
            return
        if not self._authorize(('Owner','Employee','Customer')):
            return
        allowed = self.allowed_pages()
        if page not in allowed:
            page = 'Dashboard'
        self.current_page = page
        signature=(self.user['userID'],self.user['role'],self.theme_name,
                   self.accessibility.options['contrast'])
        if getattr(self,'_shell_signature',None)==signature:
            if animate:self._animate_navigation(page)
            self._display_page(page)
            return
        self.unbind('<Return>')
        self.clear()
        base = tk.Frame(self, bg=LIGHT)
        base.pack(fill='both', expand=True)
        sidebar = tk.Frame(base, bg=DARK, width=230)
        sidebar.pack(side='left', fill='y')
        sidebar.pack_propagate(False)
        tk.Label(sidebar, text='●  ONIGIRI', bg=DARK, fg=SIDE_ACCENT,
                 font=(FONT, 17, 'bold'), padx=12, pady=25).pack(fill='x')
        tk.Frame(sidebar, bg=SIDE_DIVIDER, height=1).pack(fill='x', padx=18, pady=(0, 22))
        # The new combined system contains more than a screenful of modules.
        # Keep all of them reachable at 768p / 1080p using a scrollable sidebar.
        nav_shell = tk.Frame(sidebar, bg=DARK)
        nav_shell.pack(fill='both', expand=True)
        pages=[name for name in allowed if name not in ('Settings','My profile')]
        self.nav_canvas=SidebarNavigation(nav_shell,pages,self.navigate,
            palette=self._dropdown_palette,text_size=self.accessibility.options['text_size'],
            announce=lambda widget:self.accessibility.read_focus(widget) if
                self.accessibility.options['narration'] else None)
        nav_scroll=AutoScrollbar(nav_shell,orient='vertical',command=self.nav_canvas.yview)
        self.nav_canvas.configure(yscrollcommand=nav_scroll.set)
        nav_scroll.pack(side='right',fill='y')
        self.nav_canvas.pack(side='left',fill='both',expand=True)
        self.nav_canvas.set_target(page)
        if page in self.nav_canvas.labels:
            self.nav_canvas.highlight(self.nav_canvas.row_top(page))
        tk.Label(sidebar, text=f"{self.user['name'].upper()}\n{self.user['role']} | {self.user['username']}",
                 justify='center', bg=DARK, fg=SIDE_MUTED, font=(FONT,10), pady=12).pack(fill='x')
        self.footer_buttons={}
        profile=tk.Button(sidebar,text='My Profile',command=lambda:self.navigate('My profile'),
            bg=ACCENT if page=='My profile' else SIDE_BUTTON,fg='white',bd=0,highlightthickness=0,
            font=(FONT,11,'bold'),pady=12)
        profile.pack(fill='x',padx=12,pady=(0,10));hover_button(profile,sidebar=sidebar)
        self.footer_buttons['My profile']=profile
        icon_row=tk.Frame(sidebar,bg=DARK)
        icon_row.pack(fill='x',padx=12,pady=(0,10))
        icon_row.columnconfigure((0,1),weight=1,uniform='footer')
        if not getattr(self,'_footer_images',None):
            self._footer_images={name:tk.PhotoImage(master=self,file=resource(name.lower()+'.png'))
                                 for name in ('Accessibility','Settings')}
        for column,name in enumerate(('Accessibility','Settings')):
            button=tk.Button(icon_row,image=self._footer_images[name],text='',
                command=self.accessibility_dialog if name=='Accessibility' else lambda:self.navigate('Settings'),
                bg=ACCENT if page==name else SIDE_BUTTON,fg='white',bd=0,highlightthickness=0,
                height=profile.winfo_reqheight(),padx=0,pady=0,takefocus=True,cursor='hand2')
            button.accessible_name=name
            button.bind('<Return>',lambda event,b=button:(b.invoke(),'break')[1])
            button.grid(row=0,column=column,sticky='ew',padx=(0,5) if column==0 else (5,0))
            hover_button(button,sidebar=sidebar);self.footer_buttons[name]=button
        def size_footer(event):
            for name in ('Accessibility','Settings'):
                button=self.footer_buttons[name]
                if int(button.cget('height'))!=event.height:button.configure(height=event.height)
        profile.bind('<Configure>',size_footer,add='+')
        container = tk.Frame(base, bg=LIGHT)
        container.pack(side='left', fill='both', expand=True)
        top = tk.Frame(container, bg=LIGHT, pady=11)
        top.pack(fill='x',padx=PAGE_INSET)
        top.columnconfigure(0,weight=1,uniform='header')
        top.columnconfigure(1,weight=3,uniform='header')
        top.columnconfigure(2,weight=1,uniform='header')
        self.clock_label=tk.Label(top,bg=LIGHT,fg=MUTED,font=(FONT,10,'bold'),anchor='w',padx=0,bd=0)
        self.clock_label.grid(row=0,column=0,sticky='ew')
        self._tick_clock()
        self.header_title=tk.Label(top,text=title_label(page),fg=INK,bg=LIGHT,font=(FONT,22,'bold'),anchor='center')
        self.header_title.grid(row=0,column=1,sticky='ew')
        account_actions=tk.Frame(top,bg=LIGHT)
        account_actions.grid(row=0,column=2,sticky='e')
        action_button(account_actions,'Log out',self.show_auth,primary=False,small=True).pack(side='left',padx=(0,8))
        action_button(account_actions,'Exit',self.exit_application,primary=False,small=True).pack(side='left')
        self._mount_notice(container,mode='header')
        # The page itself scrolls. Buttons, summaries and tables cannot disappear
        # underneath the bottom edge on shorter laptop and tablet-size windows.
        page_shell=tk.Frame(container,bg=LIGHT)
        page_shell.pack(fill='both',expand=True)
        self.page_canvas=tk.Canvas(page_shell,bg=LIGHT,highlightthickness=0)
        page_scroll=AutoScrollbar(page_shell,orient='vertical',command=self.page_canvas.yview)
        self._page_window=self.page_canvas.create_window((0,0),anchor='nw')
        header_gutter=0
        def resize_page(event):
            nonlocal header_gutter
            self.page_canvas.itemconfigure(self._page_window,width=event.width)
            gutter=max(0,page_shell.winfo_width()-event.width)
            if gutter!=header_gutter:
                header_gutter=gutter
                top.pack_configure(padx=(PAGE_INSET,PAGE_INSET+gutter))
        self.page_canvas.bind('<Configure>',resize_page)
        self.page_canvas.configure(yscrollcommand=page_scroll.set)
        page_scroll.pack(side='right',fill='y')
        self.page_canvas.pack(side='left',fill='both',expand=True)
        self.page_canvas.bind('<MouseWheel>',self._scroll_page)
        self.page_canvas.bind('<Button-4>',lambda _e:scroll_if_needed(self.page_canvas,-2))
        self.page_canvas.bind('<Button-5>',lambda _e:scroll_if_needed(self.page_canvas,2))
        self._shell_signature=signature
        self._display_page(page)

        def reveal():
            self._page_after=None
            self._reveal_navigation(page)
        self._page_after=self.after_idle(reveal)
        self._warm_pages=[name for name in allowed if name!=page]
        self._pause_page_preparation()

    def _cancel_page_preparation(self):
        if self._warm_after is not None:
            self.after_cancel(self._warm_after)
            self._warm_after=None

    def _pause_page_preparation(self,_event=None):
        if self._warm_pages:
            self._cancel_page_preparation()
            self._warm_pointer=self.winfo_pointerxy()
            self._warm_after=self.after(850,self._prepare_next_page)

    def _prepare_next_page(self):
        self._warm_after=None
        if not self.user or not self._warm_pages:
            return
        point=self.winfo_pointerxy()
        if (self.state()!='normal' and self.state()!='zoomed') or (
            point!=self._warm_pointer or self.grab_current() or
            self._page_after is not None or self._nav_after is not None or
            any(isinstance(child,tk.Toplevel) and child.winfo_viewable()
                for child in self.winfo_children())
        ):
            self._pause_page_preparation()
            return
        revision=self._page_revision()
        if revision is None or self._active_view is None or self._active_view.revision!=revision:
            self._pause_page_preparation()
            return

        page=self._warm_pages.pop(0)
        if page in self.allowed_pages() and page not in self._page_cache:
            previous_page,previous_body=self.current_page,self.body
            controls={name:getattr(self,name,None) for name in self._page_controls}
            self._warming_page=True
            try:
                self.current_page=page
                view=self._build_page(revision)
                if view.revision is not None:
                    view.prepared=True
                    self._page_cache[page]=view
                else:
                    view.body.destroy()
            except PagePreparationDeferred:
                self.body.destroy()
            finally:
                self._warming_page=False
                self.current_page,self.body=previous_page,previous_body
                self._restore_page_controls(controls)
        if self._warm_pages:
            self._warm_pointer=point
            self._warm_after=self.after(140,self._prepare_next_page)

    def _page_revision(self):
        # All business writes use separate connections. data_version detects
        # their commits and edits made by the CLI or another desktop session.
        try:
            stat=self.db_path.stat()
            identity=stat.st_dev,stat.st_ino
            if self._page_file!=identity:
                self._close_page_reader()
                uri=self.db_path.resolve().as_uri()+'?mode=ro'
                self._page_reader=sqlite3.connect(uri,uri=True)
                self._page_file=identity
            return self._page_reader.execute('PRAGMA data_version').fetchone()[0]
        except (sqlite3.Error, OSError):
            self._close_page_reader()
            return None

    def _close_page_reader(self):
        if self._page_reader is not None:
            self._page_reader.close()
            self._page_reader=None
            self._page_file=None
            for view in self._page_cache.values():
                view.revision=None

    def _restore_page_controls(self, controls):
        for name in self._page_controls:
            setattr(self,name,controls.get(name))

    def _build_page(self,revision):
        body=tk.Frame(self.page_canvas,bg=LIGHT,padx=PAGE_INSET,pady=12)
        view=DesktopPage(body,revision)
        self.body=body
        self._restore_page_controls({})
        if not self._render_current_page():
            view.revision=None
        view.controls={name:getattr(self,name,None) for name in self._page_controls}

        def resize(event):
            if self._active_view is view:
                self.page_canvas.config(scrollregion=(0,0,event.width,event.height))
        body.bind('<Configure>',resize)
        return view

    def _initialize_page_data(self,page):
        if page=='Loyalty':
            self.loyalty.ensure_sample_rewards()
        elif page=='Accounting':
            self.accounting.sync_completed_orders()

    def _display_page(self,page):
        revision=self._page_revision()
        previous=self._active_view
        if previous is not None:
            previous.controls={name:getattr(self,name,None) for name in self._page_controls}
            previous.scroll=self.page_canvas.yview()[0]
        view=self._page_cache.get(page)
        stale=None
        if view is None or revision is None or view.revision!=revision:
            stale=view
            view=self._build_page(revision)
            self._page_cache[page]=view
        elif view.prepared:
            view.prepared=False
            if page in ('Loyalty','Accounting'):
                try:
                    self._initialize_page_data(page)
                except (ValueError,sqlite3.Error,OSError):
                    revision=None  # Let the regular render display the error.
                else:
                    revision=self._page_revision()
                if revision is None or revision!=view.revision:
                    stale=view
                    view=self._build_page(revision)
                    self._page_cache[page]=view
        self.body=view.body
        self._restore_page_controls(view.controls)
        self._active_view=view
        if view is not previous:
            width=self.page_canvas.winfo_width()
            self.page_canvas.itemconfigure(self._page_window,window=self.body,width=width)
            self.page_canvas.configure(scrollregion=(0,0,width,self.body.winfo_reqheight()))
            self.page_canvas.yview_moveto(view.scroll)
        if stale is not None:
            stale.body.destroy()
        title=title_label(page)
        if self.header_title.cget('text')!=title:
            self.header_title.config(text=title)
        self._select_footer(page)

    def _select_footer(self,page):
        for name,button in self.footer_buttons.items():
            color=ACCENT if name==page else SIDE_BUTTON
            if getattr(button,'_normal_bg',None)!=color:
                button_colors(button,color)

    def _cancel_nav_animation(self):
        pending=getattr(self,'_nav_after',None)
        if pending:self.after_cancel(pending)
        self._nav_after=None

    def _animate_navigation(self,page,*,on_finished=None):
        self._cancel_nav_animation()
        canvas=self.nav_canvas
        canvas.set_text_size(self.accessibility.options['text_size'])
        canvas.set_target(page)
        if page not in canvas.labels:
            canvas.highlight(None)
            if on_finished:on_finished()
            return
        self._reveal_navigation(page)
        end=canvas.row_top(page)
        start=end if canvas.highlight_top is None else canvas.highlight_top
        visible_top=canvas.canvasy(0)
        start=max(visible_top-canvas.row_height,min(start,visible_top+canvas.winfo_height()))
        started=perf_counter()

        def step():
            self._nav_after=None
            progress=1 if self.reduced_motion or start==end else min(1,(perf_counter()-started)/.16)
            fraction=progress*progress*(3-2*progress)
            canvas.highlight(round(start+(end-start)*fraction))
            if progress<1:
                self._nav_after=self.after(12,step)
            elif on_finished:
                on_finished()

        step()

    def _reveal_navigation(self,page):
        self.nav_canvas.reveal(page)

    def _render_current_page(self):
        pages = {'Dashboard':self.page_dashboard, 'Inventory':self.page_inventory,
                 'Recipes':self.page_recipes, 'Orders':self.page_orders,
                 'Suppliers':self.page_suppliers, 'Purchase orders':self.page_purchases,
                 'Alerts':self.page_alerts, 'Inventory history':self.page_history,
                 'Loyalty':self.page_loyalty, 'My profile':self.page_profile,
                 'Settings':self.page_settings,
                 'Users':self.page_users, 'Demo & backups':self.page_demo,
                 'Accounting':self.page_accounting, 'Payroll':self.page_payroll,
                 'Feedback':self.page_feedback, 'Trends':self.page_trends}
        try:
            if not self._warming_page:
                self._initialize_page_data(self.current_page)
            pages[self.current_page]()
            def normalize(parent):
                for child in parent.winfo_children():
                    if isinstance(child,tk.Button):
                        child.configure(text=title_label(child.cget('text')))
                        hover_button(child)
                    normalize(child)
            normalize(self.body)
            return True

        except (ValueError, sqlite3.Error, OSError) as exc:
            tk.Label(self.body, text=f'Unable to load page: {exc}', fg=RED,
                     bg=LIGHT, font=(FONT, 11)).pack(anchor='w')
            return False

    def _scroll_page(self, event):
        return scroll_if_needed(self.page_canvas,-1 if event.delta>0 else 1)

    def _route_page_scroll(self, event):
        canvas=getattr(self,'page_canvas',None)
        if not canvas or not canvas.winfo_exists():return
        if not str(event.widget).startswith(str(canvas)+'.'):return
        if isinstance(event.widget,(ttk.Treeview,ttk.Combobox,ttk.Entry,tk.Text,tk.Entry)):return
        up=getattr(event,'delta',0)>0 or getattr(event,'num',0)==4
        return scroll_if_needed(canvas,-2 if up else 2)

    def _tick_clock(self):
        if self.clock_label.winfo_exists():
            self.clock_label.config(text=datetime.now(EST).strftime('%H:%M:%S %b %d, %Y EST'))
            if getattr(self,'feedback_badge',None) and self.feedback_badge.winfo_exists() and self.user and self.user['role'] in ('Owner','Employee'):
                try:
                    count=len(self.feedback.view_feedback(self.user['userID'],status='Submitted'))
                    self.feedback_badge.config(text=title_label(f'\U0001f514 Feedback ({count} awaiting review)'))
                except ValueError:pass
            self._clock_after_id=self.after(1000,self._tick_clock)

    def destroy(self):
        self._cancel_page_preparation()
        self._cancel_page_request()
        self._close_page_reader()
        self._cancel_notice_timer()
        if hasattr(self,'accessibility'):self.accessibility.close()
        self._cancel_nav_animation()
        if getattr(self,'_clock_after_id',None):
            self.after_cancel(self._clock_after_id)
            self._clock_after_id=None
        super().destroy()

    def allowed_pages(self):
        if self.user['role'] == 'Customer':
            return ['Dashboard', 'Loyalty', 'Feedback', 'My profile', 'Settings']
        pages = ['Dashboard','Inventory','Recipes','Orders','Suppliers',
                 'Purchase orders','Alerts','Inventory history','Loyalty','Feedback','Trends','My profile','Settings']
        if self.user['role']=='Owner':
            pages += ['Accounting','Payroll','Users','Demo & backups']
        return pages

    def section(self, title, subtitle=None, buttons=None):
        """Centered headings and a responsive action grid; no clipped toolbar buttons."""
        heading=tk.Frame(self.body,bg=LIGHT)
        heading.pack(fill='x',pady=(0,12))
        tk.Label(heading,text=title_label(title),font=(FONT,16,'bold'),fg=INK,bg=LIGHT,
                 justify='center').pack(fill='x',pady=(2,3))
        if subtitle:
            text=tk.Label(heading,text=subtitle,font=(FONT,10),fg=MUTED,bg=LIGHT,
                          justify='center')
            text.pack(fill='x',pady=(0,7))
            heading.bind('<Configure>',lambda e:text.configure(wraplength=max(180,e.width-22)))
        actions=buttons or []
        if not actions:return []
        panel=tk.Frame(heading,bg=LIGHT)
        panel.pack(fill='x',pady=(8,7))
        widgets=[action_button(panel,label,callback,primary=((i==0 and label!='Restore backup') or label=='Factory reset'),small=True,danger=(label=='Factory reset'))
                 for i,(label,callback) in enumerate(actions)]
        state={'cols':None}
        def reflow(event=None):
            width=event.width if event is not None else panel.winfo_width()
            cols=action_columns(width)
            if state['cols']==cols:return
            state['cols']=cols
            for b in widgets:b.grid_forget()
            for j in range(5):
                track=j//2
                button_column=j%2==0 and track<cols
                panel.columnconfigure(j,weight=int(button_column),
                    uniform='actions' if button_column else '',
                    minsize=ACTION_GAP if j%2 and track<cols-1 else 0)
            for i,b in enumerate(widgets):
                b.grid(row=i//cols,column=2*(i%cols),sticky='ew',pady=4)
        panel.bind('<Configure>',reflow)
        return widgets

    def catalog_photo(self, name, *, fallback):
        if not hasattr(self, '_catalog_paths'):
            self._catalog_paths = {path.stem: path for path in resource('catalog').glob('*.png')}
            self._catalog_images = {}
        key = ' '.join(''.join(c if c.isalnum() else ' ' for c in name.casefold()).split())
        if key not in self._catalog_paths:
            key = fallback
        if key not in self._catalog_images:
            self._catalog_images[key] = tk.PhotoImage(master=self, file=self._catalog_paths[key])
        return self._catalog_images[key]

    def table(self, rows, cols, *, height=12, parent=None, **options):
        """Filter, sort, and horizontally scroll every management table.

        Search is case-insensitive; numeric values sort numerically. Header clicks
        also sort. The controls and list remain usable at narrow window sizes.
        """
        if self._warming_page and len(rows)>250:
            raise PagePreparationDeferred()
        wrap=card(parent or self.body,12)
        body=getattr(self,'body',None)
        in_page=parent is None or (body is not None and str(parent).startswith(str(body)+'.'))
        wrap.pack(fill='x',pady=(0,14))
        original_cols=cols
        cols=[(key,title_label(title)) for key,title in cols]
        keys=[key for key,_ in cols]
        if not keys:
            tk.Label(wrap,text='No records yet.',font=(FONT,11),bg=SURFACE,
                     fg=MUTED,justify='center',pady=20).pack(fill='x')
            if in_page:self.data_tree=None
            return None
        dataset=[dict(r) for r in rows]
        toolbar=tk.Frame(wrap,bg=SURFACE)
        toolbar.pack(fill='x',pady=(0,9))
        # Controls wrap into two rows to remain usable on 1024px displays.
        controls=tk.Frame(toolbar,bg=SURFACE)
        controls.pack(fill='x')
        query=tk.StringVar()
        filter_var=tk.StringVar(value='All Columns')
        sort_var=tk.StringVar(value=title_label(options.get('sort_by',cols[0][1])))
        direction=tk.StringVar(value=options.get('direction','Ascending'))
        status_field=next((k for k in ('status','transactionType','role','isActive') if k in keys),None)
        contracts={
            'Alerts':('status',['Open','Reviewed','Closed'],'low-stock alerts'),
            'Orders':('status',['Pending','Completed','Cancelled'],'orders'),
            'Purchase orders':('status',['Confirmed','Partially Received','Received'],'purchase orders'),
            'Payroll':('status',['Draft','Approved','Paid'],'payroll runs'),
            'Feedback':('status',['Submitted','Reviewed'],'feedback submissions'),
            'Loyalty':('isActive',['Yes','No'],'rewards'),
            'Users':('status',['Active','Inactive'],'user accounts'),
            'Accounting':('transactionType',['Sale','Purchase','Expense','Inventory Adjustment'],'transactions')}
        contract=contracts.get(self.current_page)
        if contract and contract[0] in keys:
            status_field=contract[0];status_options=['All']+contract[1];entity=contract[2]
        else:
            status_options=['All']+sorted({format_table_value(status_field,r.get(status_field,'')) for r in dataset}) if status_field else ['All']
            entity='records'
        status=tk.StringVar(value='All')
        def label(parent,text):
            tk.Label(parent,text=title_label(text),bg=SURFACE,fg=MUTED,font=(FONT,9,'bold'),
                     justify='center').pack(fill='x',pady=(0,3))
        filter_groups=[]
        def input_group(text,widget):
            box=tk.Frame(controls,bg=SURFACE)
            filter_groups.append(box)
            label(box,text)
            widget(box).pack(fill='both',expand=True)
        def search_input(parent):
            entry=ttk.Entry(parent,textvariable=query,justify='center',font='ShopDropdownFont',style='Search.TEntry')
            entry.accessible_name='Search'
            if in_page:self.search_entry=entry
            return entry
        input_group('Search',search_input)
        input_group('Search in',lambda p:SmoothCombobox(p,values=['All Columns']+[v for _,v in cols],
             textvariable=filter_var,state='readonly',width=13))
        input_group('Sort by',lambda p:SmoothCombobox(p,values=[v for _,v in cols],
             textvariable=sort_var,state='readonly',width=12))
        input_group('Direction',lambda p:SmoothCombobox(p,values=['Ascending','Descending'],
             textvariable=direction,state='readonly',width=12))
        if status_field:
            input_group('Reward Active' if status_field=='isActive' else 'Filter '+status_field.replace('transaction','').title(),
             lambda p:SmoothCombobox(p,values=status_options,textvariable=status,
                                  state='readonly',width=12))
        # Arrange search/sort selectors in multiple rows when the app is windowed.
        filter_layout={'cols':None}
        def layout_filters(event):
            n=2 if event.width<630 else 3 if event.width<890 else len(filter_groups)
            if filter_layout['cols']==n:return
            filter_layout['cols']=n
            for group in filter_groups:group.grid_forget()
            for col in range(len(filter_groups)):
                controls.columnconfigure(col,weight=1 if col<n else 0)
            for index,group in enumerate(filter_groups):
                group.grid(row=index//n,column=index%n,sticky='nsew',padx=4,pady=4)
        controls.bind('<Configure>',layout_filters)
        # Use root window width for the initial configuration, rather than
        # depending on an after-idle callback which can fire after a page is gone.
        first_n=2 if self.winfo_width()<1160 else 3
        filter_layout['cols']=first_n
        for column in range(first_n):controls.columnconfigure(column,weight=1)
        for index,group in enumerate(filter_groups):
            group.grid(row=index//first_n,column=index%first_n,sticky='nsew',padx=4,pady=4)
        total_label=tk.Label(toolbar,bg=SURFACE,fg=MUTED,font=(FONT,9),justify='center')
        total_label.pack(fill='x',pady=(7,0))
        holder=tk.Frame(wrap,bg=SURFACE)
        holder.pack(fill='x')
        tree=ttk.Treeview(holder,columns=keys,show='headings',height=min(height,11),style='POS.Treeview')
        photo_key=options.get('photo_key')
        photo_fallback='ingredient' if photo_key=='ingredientName' else 'recipe'
        photo_width=106 if photo_key else 0
        if photo_key:
            tree.configure(show=('tree','headings'),style='Catalog.POS.Treeview')
            style=ttk.Style(tree)
            style.configure('Catalog.POS.Treeview',rowheight=max(96,round(34*self.accessibility.options['text_size']/100)))
            style.layout('Catalog.POS.Treeview.Item',[('Treeitem.image',{'sticky':''})])
            tree.column('#0',width=photo_width,minwidth=photo_width,stretch=False,anchor='center')
            tree.heading('#0',text='Image')
        preferred = preferred_table_widths(dataset, cols)
        for key,title in cols:
            tree.heading(key,text=title_label(title),anchor='center')
            alignment='center'
            tree.column(key,width=preferred[key],minwidth=85,
                        anchor=alignment,stretch=False)
        # This is shared by Accounting, Payroll, Orders, Users, Inventory,
        # Loyalty, and the other management tabs. Resize to match the window:
        # full-width headers on large screens, scrollable data on small ones.
        tree.bind('<Configure>', lambda e: size_table_columns(tree, preferred, e.width-photo_width))
        tree.bind('<ButtonRelease-1>',lambda e:size_table_columns(tree,preferred,tree.winfo_width()-photo_width),add='+')
        tree.tag_configure('hover',background=darken_color(SURFACE))
        table_hover(tree)
        vertical=AutoScrollbar(holder,command=tree.yview,orient='vertical')
        horizontal=AutoScrollbar(holder,command=tree.xview,orient='horizontal')
        tree.configure(yscrollcommand=rounded_scroll(tree,vertical),xscrollcommand=rounded_scroll(tree,horizontal))
        holder.columnconfigure(0,weight=1);holder.rowconfigure(0,weight=1)
        vertical.grid(row=0,column=1,sticky='ns')
        horizontal.grid(row=1,column=0,sticky='ew')
        tree.grid(row=0,column=0,sticky='nsew')
        if isinstance(tree.winfo_toplevel(), tk.Toplevel):
            bind_view_wheel(tree, toolbar, vertical)
        title_to_key={title:key for key,title in original_cols}
        title_to_key.update({title:key for key,title in cols})
        tree.records={}
        def sort_key(row,key):
            value=row.get(key)
            if value is None:return (2,'')
            try:return (0,float(value))
            except (TypeError,ValueError):return (1,str(value).casefold())
        empty_label=tk.Label(wrap,bg=SURFACE,fg=MUTED,wraplength=700)
        if in_page:self.empty_label=empty_label
        def redraw(*_):
            phrase=query.get().strip().casefold()
            filt=title_to_key.get(filter_var.get())
            sort=title_to_key.get(sort_var.get(),keys[0])
            data=[r for r in dataset
                  if (not phrase or any(phrase in str(r.get(k,'')).casefold()
                      for k in ([filt] if filt else keys)))
                  and (not status_field or status.get()=='All'
                       or format_table_value(status_field,r.get(status_field,''))==status.get())]
            data.sort(key=lambda r:sort_key(r,sort),reverse=(direction.get()=='Descending'))
            tree.delete(*tree.get_children())
            tree.records={}
            for row in data:
                iid=tree.insert('','end',values=[format_table_value(k,row.get(k)) for k in keys],
                                image=self.catalog_photo(row[photo_key],fallback=photo_fallback) if photo_key else '')
                tree.records[iid]=row
            if options.get('fit_rows'):
                visible_rows=max(1,min(len(data),height,11))
                if int(tree.cget('height'))!=visible_rows:
                    tree.configure(height=visible_rows)
            total_label.config(text=f'Showing {len(data)} of {len(dataset)} records')
            if not data:
                selected=status.get()
                text=(f'No {selected.lower()} {entity} to display.' if selected!='All' else f'No {entity} to display.')
                if status_field=='isActive' and selected in ('Yes','No'):
                    text='No '+('active' if selected=='Yes' else 'inactive')+' rewards to display.'
                if phrase:text+=' No records match the search text; clear the search or change filters.'
                empty_label.config(text=text);empty_label.pack(fill='x',pady=8)
            else:empty_label.pack_forget()
        query.trace_add('write',redraw)
        for v in (filter_var,sort_var,direction,status):v.trace_add('write',redraw)
        for key,title in cols:
            def sort_by(k=key,t=title):
                if sort_var.get()==t:
                    direction.set('Descending' if direction.get()=='Ascending' else 'Ascending')
                else:
                    sort_var.set(t)
                    direction.set('Ascending')
            tree.heading(key,text=title_label(title),command=sort_by)
        redraw()
        def show_detail(_event=None):
            selected=tree.selection()
            if not selected:return
            values=tree.item(selected[0],'values')
            if parent is None and self.user['role']!='Customer' and self.current_page in ('Recipes','Orders','Suppliers','Purchase orders','Loyalty'):
                self.open_record(self.current_page,values[0])
            elif parent is None and self.current_page=='Users':
                row=tree.records[selected[0]]
                role=row['role']; key={'Customer':'customerID','Owner':'ownerID','Employee':'employeeID'}[role]
                content={k:v for k,v in row.items() if k not in ('customerID','ownerID','employeeID')}
                content[key]=row.get(key)
                self.details_dialog('Full record details','\n'.join(f'{title_label(k)}: {v if v is not None else "Not recorded"}' for k,v in content.items()))
            else:self.details_dialog('Full record details', '\n'.join(f'{title}: {values[i]}' for i,(_,title) in enumerate(cols)))
        tree.bind('<Double-1>',show_detail)
        tree.bind('<Return>',show_detail)
        if in_page:
            self.data_tree=tree
            self.table_controls={'query':query,'column':filter_var,'sort':sort_var,
                                 'direction':direction,'status':status}
        tree.dataset=dataset;tree.redraw=redraw
        return tree

    def selected_id(self) -> str:
        """First column (ID) of the currently highlighted data row."""
        tree=getattr(self,'data_tree',None)
        if tree and tree.winfo_exists() and tree.selection():
            values=tree.item(tree.selection()[0],'values')
            return str(values[0]) if values else ''
        return ''

    def display_card(self, parent, title, value, detail=''):
        """Center dashboard-style card contents with responsive text wrapping.

        Dashboard, loyalty and accounting share this card renderer. Equal grid
        columns keep the card group balanced even when labels have different
        lengths; text wraps when the app is changed to a smaller window.
        """
        column = 2*len(parent.grid_slaves(row=0))
        if column:parent.columnconfigure(column-1,minsize=SUMMARY_GAP)
        parent.columnconfigure(column,weight=1,uniform='summary_cards')
        frame = card(parent)
        frame.grid(row=0,column=column,sticky='nsew')
        # Wrapped labels must not resize the same columns used to choose their
        # wrap length; that feedback can keep Tk's geometry loop running forever.
        frame.configure(width=180, height=150)
        frame.pack_propagate(False)
        heading = tk.Label(frame, text=str(title).upper(), font=(FONT, 9, 'bold'),
                           fg=MUTED, bg=SURFACE, anchor='center', justify='center')
        heading.pack(fill='x')
        amount = tk.Label(frame, text=str(value), font=(FONT, 23, 'bold'),
                          fg=INK, bg=SURFACE, anchor='center', justify='center')
        amount.pack(fill='x', pady=(7, 4))
        explanation = tk.Label(frame, text=detail, font=(FONT, 9), fg=MUTED,
                               bg=SURFACE, anchor='center', justify='center')
        explanation.pack(fill='x')

        def keep_text_inside_card(event):
            limit = max(75, event.width - 45)
            for label in (heading, amount, explanation):
                if label.cget('wraplength') != limit:
                    label.configure(wraplength=limit)
            height=max(150,sum(label.winfo_reqheight() for label in (heading,amount,explanation))+51)
            if int(frame.cget('height')) != height:
                frame.configure(height=height)

        frame.bind('<Configure>', keep_text_inside_card, add='+')
        return frame

    def page_dashboard(self):
        tk.Label(self.body, text=f"Good to see you, {self.user['name'].split()[0]}. 👋",
                 bg=LIGHT, fg=INK, font=(FONT, 21, 'bold'),justify='center').pack(fill='x', pady=(3, 6))
        tk.Label(self.body, text='Here is what is happening across your shop today.',
                 bg=LIGHT, fg=MUTED, font=(FONT, 11),justify='center').pack(fill='x', pady=(0, 26))
        row = tk.Frame(self.body, bg=LIGHT)
        row.pack(fill='x', pady=(0, 25))
        if self.user['role'] == 'Customer':
            try:
                cid = self.loyalty.customer_id_for_user(self.user['userID'])
                acc = self.loyalty.retrieve_customer_account(cid)
                balance = str(acc['pointsBalance'])
            except AccountNotFoundError:
                balance = 'Not enrolled'
            self.display_card(row, 'Loyalty points', balance, '10 points per $1 CAD')
            self.display_card(row, 'Available recipes', str(len(self.svc.recipes(available_only=True))), 'Explore the menu')
            self.display_card(row, 'My role', 'Customer', 'My profile is available')
        else:
            inv, orders, alerts = self.svc.inventory(),self.svc.customer_orders(),self.svc.alerts()
            self.display_card(row, 'Ingredients', str(len(inv)), 'Tracked stock items')
            self.display_card(row, 'Orders', str(len(orders)), 'Pending and completed')
            self.display_card(row, 'Low stock', str(len(alerts)), 'Items needing attention')
        if self.user['role'] in ('Owner','Employee'):
            count=len(self.feedback.view_feedback(self.user['userID'],status='Submitted'))
            self.feedback_badge=action_button(self.body,f'\U0001f514 Feedback ({count} awaiting review)',
                lambda:self.navigate('Feedback'),primary=False,small=True)
            self.feedback_badge.pack(fill='x',pady=(0,12))
        panel = card(self.body, 26)
        panel.pack(fill='x')
        tk.Label(panel, text='QUICK ACTIONS', bg=SURFACE, fg=MUTED,
                 font=(FONT, 10, 'bold'), anchor='center', justify='center').pack(fill='x', pady=(0,15))
        shortcuts = self.quick_actions()
        action_grid=tk.Frame(panel,bg=SURFACE)
        action_grid.pack(fill='x')
        quick_buttons=[action_button(action_grid,label,lambda p=page:self.navigate(p),
                                     primary=False,small=True) for label,page in shortcuts]
        quick_layout={'cols':None}
        def reflow_quick(e):
            cols=1 if e.width<460 else 2 if e.width<850 else 3
            if quick_layout['cols']==cols:return
            quick_layout['cols']=cols
            for b in quick_buttons:b.grid_forget()
            for col in range(3):action_grid.columnconfigure(col,weight=1 if col<cols else 0)
            for i,b in enumerate(quick_buttons):b.grid(row=i//cols,column=i%cols,
                                                     sticky='ew',padx=4,pady=5)
        action_grid.bind('<Configure>',reflow_quick)
        initial_cols=2
        quick_layout['cols']=initial_cols
        for col in range(initial_cols):action_grid.columnconfigure(col,weight=1)
        for i,b in enumerate(quick_buttons):b.grid(row=i//initial_cols,column=i%initial_cols,
                                                 sticky='ew',padx=4,pady=5)
        tk.Label(self.body, text='All features share one local SQLite database. There is no real card payment processing.',
                 bg=LIGHT, fg=MUTED, font=(FONT, 9),justify='center',wraplength=650).pack(fill='x', pady=20)

    @requires_role('Owner', 'Employee')
    def page_inventory(self):
        self.section('Inventory overview','Stock levels and reorder thresholds',[
            ('+ New ingredient',self.new_ingredient),('Adjust stock',self.adjust_stock),
            ('Set reorder level',self.set_reorder),('Receive stock',self.receive_stock)])
        rows = [{**r, 'stockStatus': 'LOW' if r['quantityOnHand'] < r['reorderLevel'] else 'OK'}
                for r in self.svc.inventory()]
        self.table(rows,[('ingredientID','ID'),('ingredientName','Ingredient'),('unit','Unit'),
                         ('quantityOnHand','On hand'),('reorderLevel','Reorder at'),('stockStatus','Stock status')],photo_key='ingredientName')

    @requires_role('Owner', 'Employee')
    def new_ingredient(self):
        a=self.ask('Add ingredient',[('name','Ingredient name','','text'),('unit','Unit (g / ml / pieces)','','text'),
          ('qty','Starting quantity','0','text'),('level','Reorder level','0','text')])
        if a:self.run_action(lambda:self.svc.add_ingredient(a['name'],a['unit'],a['qty'],a['level'],self.user['userID']),success='Ingredient added.')

    @requires_role('Owner', 'Employee')
    def set_reorder(self):
        a=self.ask('Update reorder level',[('id','Ingredient ID',self.selected_id(),'text'),('level','New reorder level','','text')])
        if a:self.run_action(lambda:self.svc.set_reorder_level(a['id'],a['level']),success='Reorder level updated.')

    @requires_role('Owner', 'Employee')
    def adjust_stock(self):
        a=self.ask('Adjust inventory',[('id','Ingredient ID',self.selected_id(),'text'),('mode','Action','add','choice',['add','remove']),
          ('qty','Quantity','','text'),('note','Reason (optional)','','text'),
          ('amount','Accounting value CAD (optional)','','text')],
          'Leave the value blank for a quantity-only adjustment. No price is assumed.',focus='qty' if self.selected_id() else 'id')
        if a:
            def save():
                self.svc.updateQuantity(a['id'],a['mode'],a['qty'],self.user['userID'],a['note'],
                    accounting_amount=a['amount'] if a['amount'] else None)
            self.run_action(save,success='Stock adjusted. ' +
                ('An Inventory Adjustment was posted to accounting.' if a['amount'] else
                 'No financial entry was posted because no value was provided.'))

    @requires_role('Owner', 'Employee')
    def receive_stock(self):
        selected=self.selected_id() if self.current_page=='Inventory' else ''
        a=self.ask('Receive supplier delivery',[('id','Ingredient ID',selected,'text'),('qty','Quantity received','','text'),
           ('supplier','Supplier ID (optional)','','text'),('order','Purchase order ID (optional)','','text'),
           ('amount','Invoice amount CAD (optional)','','text'),('reference','Invoice reference (optional)','','text'),
           ('invoice_date','Invoice date (YYYY-MM-DD, blank = today)','','text')],
           'Receive one ingredient per action. Enter only the invoice value for this receipt; do not repeat a full invoice on each line.',focus='qty' if selected else 'id')
        if a:
            self.run_action(lambda:self.svc.receive_delivery({_ident(a['id'], 'Ingredient ID'):a['qty']},self.user['userID'],
                  supplier_id=_ident(a['supplier'], 'Supplier ID') if a['supplier'] else None,
                  purchase_order_id=_ident(a['order'], 'Purchase order ID') if a['order'] else None,
                  purchase_amount=a['amount'] if a['amount'] else None,
                  invoice_reference=a['reference'],invoice_date=a.get('invoice_date','')),success='Delivery recorded. ' +
                  ('A Purchase was posted to accounting.' if a['amount'] else
                   'No financial Purchase was posted because no invoice amount was provided.'))

    @requires_role('Owner', 'Employee')
    def page_recipes(self):
        actions=[] if self.user['role']=='Customer' else [('+ New recipe',self.new_recipe),
            ('Add / update ingredient',self.recipe_ingredient),('Remove ingredient',self.remove_recipe_ingredient),('View ingredients',self.show_recipe_ingredients),
            ('Set menu availability',self.set_menu_availability)]
        self.section('Menu recipes','Current dishes and ingredient lists',actions)
        self.table(self.svc.recipes(),[('recipeID','Recipe ID'),('name','Recipe'),('price','Price CAD'),
                                       ('isAvailable','Available')],photo_key='name',fit_rows=True)

    @requires_role('Owner', 'Employee')
    def set_menu_availability(self):
        form = self.ask('Set menu availability', [
            ('id','Recipe ID',self.selected_id(),'text'),
            ('status','Status','Available','choice',('Available','Unavailable'))])
        if form:
            self.run_action(lambda: self.svc.set_menu_availability(
                form['id'], form['status']=='Available', user_id=self.user['userID']),
                success='Menu availability updated.')

    @requires_role('Owner', 'Employee')
    def new_recipe(self):
        a=self.ask('Create recipe',[('name','Recipe name','','text'),('price','Price (CAD)','0','text')])
        if a:self.run_action(lambda:self.svc.add_recipe(a['name'],a['price']),success='Recipe created.')

    @requires_role('Owner', 'Employee')
    def recipe_ingredient(self):
        a=self.ask('Assign recipe ingredient',[('recipe','Recipe ID','','text'),
          ('ingredient','Ingredient ID','','text'),('qty','Quantity required per serving','','text')])
        if a:self.run_action(lambda:self.svc.set_recipe_ingredient(a['recipe'],a['ingredient'],a['qty']),success='Recipe ingredient saved.')

    @requires_role('Owner', 'Employee')
    def remove_recipe_ingredient(self):
        a=self.ask('Remove recipe ingredient',[('recipe','Recipe ID','','text'),
              ('ingredient','Ingredient ID','','text')],
              'Removes this ingredient requirement from the chosen recipe.',confirm='Remove ingredient')
        if a and messagebox.askyesno('Confirm','Remove this ingredient from the recipe?',parent=self):
            self.run_action(lambda:self.svc.remove_recipe_ingredient(a['recipe'],a['ingredient']),
                            success='Ingredient removed from recipe.')

    @requires_role('Owner', 'Employee')
    def show_recipe_ingredients(self):
        a=self.ask('View recipe ingredients',[('recipe','Recipe ID','','text')],confirm='View')
        if a:
            rows=self.run_action(lambda:self.svc.recipe_ingredients(a['recipe']),refresh=False)
            if rows is not None:self._records_dialog('Recipe ingredients',rows)

    @requires_role('Owner', 'Employee')
    def page_orders(self):
        actions=[('+ New order',self.new_order),('Complete order',self.complete_order),
                 ('Cancel order',self.cancel_order),('Assign customer',self.assign_order_customer),
                 ('View order lines',self.show_order_lines)]
        if self.user['role']=='Owner':
            actions.append(('Delete order',self.delete_order))
        self.section('Customer orders','Track pending and completed orders; order completion deducts inventory',actions)
        self.table(self.svc.customer_orders(),[('orderID','Order ID'),('orderDate','Date'),
                     ('customerID','Customer ID'),('totalAmount','Total CAD'),('status','Status'),('recipesCount','Recipes')],
                   direction='Descending')

    @requires_role('Owner', 'Employee')
    def new_order(self):
        recipes=self.svc.recipes(available_only=True)
        if not recipes:
            messagebox.showinfo('No recipes yet','Create a recipe and assign its ingredients first.',parent=self)
            return
        dialog=OrderComposer(self,recipes)
        if not dialog.result:return

        def save_order():
            walk_in='Walk-in (no customer)'
            choices={walk_in:None}
            for customer in self.loyalty.list_customers(self.user['userID']):
                if customer['userStatus']!='Active':continue
                loyalty=customer['loyaltyStatus']
                if loyalty=='Active':
                    loyalty=f"{customer['pointsBalance'] or 0:,} points"
                label=(f"{customer['customerID']}: {customer['name']} "
                       f"(User ID {customer['userID']}) - {loyalty}")
                choices[label]=customer['customerID']
            form=self.ask('Customer (optional)',[('cid','Customer',walk_in,'choice',tuple(choices))],
                          'Choose by Customer ID or name. A pending order earns points and posts a Sale when checkout is completed.',
                          confirm='Save pending order')
            if form is None:return None
            if form['cid'] not in choices:
                raise InventoryError('Choose a customer from the list or select Walk-in.')
            cid=choices[form['cid']]
            return self.svc.create_customer_order(dialog.result,self.user['userID'],cid),cid

        saved=self.run_action(save_order)
        if saved is None:return
        order_id,cid=saved
        if self.current_page=='Orders':
            tree=self.data_tree
            for row,record in tree.records.items():
                if record['orderID']==order_id:
                    tree.selection_set(row)
                    tree.focus(row)
                    tree.see(row)
                    break
        notice=f'Order #{order_id} was created as Pending.'
        if cid is not None and messagebox.askyesno(
                'Order saved',f'{notice}\n\nComplete checkout now?',default=messagebox.NO,parent=self):
            if self.run_action(lambda:self._checkout_order(order_id),refresh=False):
                return
        self.show_success(notice)

    @requires_role('Owner', 'Employee')
    def assign_order_customer(self):
        a=self.ask('Assign customer to pending order',[('id','Order ID',self.selected_id(),'text'),
                   ('cid','Customer User ID','','text')],
                   'Find a Customer User ID in Loyalty → Find customer or the Customers list.')
        if a:self.run_action(lambda:self.svc.set_order_customer(int(a['id']),role_id(self.db_path,a['cid'],'Customer')),
                             success='Order assigned to customer.')

    @requires_role('Owner', 'Employee')
    def complete_order(self):
        a=self.ask('Complete pending order',[('id','Pending order ID',self.selected_id(),'text')],
                   'Confirm payment received outside the app. Completion deducts stock and records the sale.',
                   confirm='Continue')
        if not a:return
        self.run_action(lambda:self._checkout_order(_ident(a['id'], 'Order ID')),refresh=False)

    def _checkout_order(self, order_id):
        order=self.svc.order_details(order_id)
        if order['status'] != 'Pending':
            raise InventoryError('Only a Pending order can be completed. No stock or points were changed.')
        cid=order.get('customerID')
        if cid:
            status=self.loyalty.customer_status(cid)
            apply_loyalty=False
            if not status['accountActive']:
                messagebox.showinfo('Customer inactive', 'The Customer login is inactive. This order can be completed without loyalty.', parent=self)
            elif status['loyaltyAccountID'] is None:
                if messagebox.askyesno('Enroll customer', 'This customer is not enrolled. Enroll now so this order earns points?', parent=self):
                    self.loyalty.enroll_existing_customer(status['userID'],self.user['userID'])
                    apply_loyalty=True
            elif status['loyaltyStatus'] != 'Active':
                messagebox.showinfo('Loyalty suspended', 'An Owner must reactivate loyalty to earn or redeem points. This order can be completed without loyalty.', parent=self)
            else:
                apply_loyalty=True
            if apply_loyalty:
                self.loyalty.ensure_sample_rewards()
                balance=self.loyalty.retrieve_customer_account(cid)['pointsBalance']
                earn_only='Earn points only'
                choices={earn_only:None}
                for reward in self.loyalty.rewards():
                    if reward['pointsCost']>balance:continue
                    discount=money(reward['discountAmount'])
                    label=(f"{reward['rewardID']}: {reward['name']} - "
                           f"{reward['pointsCost']:,} pts")
                    if reward['discountAmount']>order['totalAmount']:
                        label+=f" (minimum order {discount})"
                    else:
                        label+=f" ({discount} off)"
                    choices[label]=reward
                help_text=(f"Customer #{cid} ({status['name']}) has {balance:,} points. "
                           f"Order total: {money(order['totalAmount'])}. ")
                help_text+=('Options with a minimum order require a larger cart.' if len(choices)>1
                            else 'No rewards are affordable yet. You can still earn points.')
                while True:
                    loyalty_form=self.ask('Loyalty checkout',[('reward','Reward',earn_only,'choice',tuple(choices))],
                                          help_text,confirm='Review checkout')
                    if loyalty_form is None:return
                    if loyalty_form['reward'] not in choices:
                        raise ValueError('Choose one of the listed rewards or Earn points only.')
                    selected_reward=choices[loyalty_form['reward']]
                    if not selected_reward or selected_reward['discountAmount']<=order['totalAmount']:
                        break
                    messagebox.showinfo('Minimum order for reward',
                        f"This reward requires an order of at least {money(selected_reward['discountAmount'])}. "
                        "Choose another reward or earn points only.",parent=self)
                reward=selected_reward['rewardID'] if selected_reward else None
                quote=self.loyalty.preview_purchase(cid,order_id,reward_id=reward)
                if not messagebox.askyesno('Confirm order',
                   f'Complete order #{order_id}?\nOriginal: {money(quote.purchase_amount)}\n'
                   f'Discount: {money(quote.discount_amount)}\nNet sale: {money(quote.final_amount)}\n'
                   f'Points: {quote.previous_balance} - {quote.points_redeemed} + {quote.points_earned} = {quote.new_balance}',parent=self):return
                method = self.checkout_payment_method(quote.final_amount)
                if method is None:return
                result=self.loyalty.complete_order_with_loyalty(
                    self.user['userID'],cid,order_id,reward_id=reward,payment_method=method,
                    expected_amount=float(quote.final_amount))
                self.show_page(self.current_page)
                receipt=self.loyalty.generate_receipt(result['loyaltyTransactionID'])
                sale_message = ('Net Sale posted to accounting.' if result['accounting_transaction_id']
                                else 'No financial Sale was posted for this zero-value order.')
                self.show_success('Order completed. Inventory, payment and loyalty were saved. '+sale_message,
                    details=lambda:self.details_dialog('Order receipt',receipt),detail_label='View Receipt')
                return True
        if messagebox.askyesno('Confirm order',
                f'Complete order #{order_id} and deduct inventory? Customer loyalty is not applied.',parent=self):
            method = self.checkout_payment_method(order['totalAmount'])
            if method is None:return
            result=self.svc.completeOrder(order_id,self.user['userID'],payment_method=method,
                                          expected_amount=order['totalAmount'])
            self.show_page(self.current_page)
            self.show_success('Inventory deducted. ' +
                ('Sale posted to accounting.' if result.get('accounting_transaction_id') else
                 'No financial Sale was posted for this zero-value order.'))
            return True
    def checkout_payment_method(self, amount):
        choices = (NO_PAYMENT_DUE,) if amount == 0 else PAYMENT_METHODS
        form = self.ask('Confirm payment', [('method','Payment method',choices[0],'choice',choices)],
                        f'Amount due: {money(amount)}. Record the payment received outside the app.',
                        confirm='Complete order')
        return form['method'] if form else None

    @requires_role('Owner')
    def delete_order(self):
        form=self.ask('Delete order',[('id','Order ID',self.selected_id(),'text')],
                      'Remove an order from the Orders list and forecasts. Stock, payments, loyalty and accounting history are retained.',
                      confirm='Review order')
        if not form:return

        def delete():
            order=self.svc.order_details(form['id'])
            order_id=order['orderID']
            if messagebox.askyesno('Delete order',
                f"Delete order #{order_id} ({order['status']}, {money(order['totalAmount'])}) from Orders and forecasts?",
                parent=self):
                self.svc.delete_customer_order(order_id,self.user['userID'])
                self.show_page('Orders')
                self.show_success(f'Order #{order_id} removed from Orders and forecasts.')
        self.run_action(delete,refresh=False)

    @requires_role('Owner', 'Employee')
    def cancel_order(self):
        a=self.ask('Cancel order',[('id','Pending order ID',self.selected_id(),'text')],confirm='Cancel order')
        if a:self.run_action(lambda:self.svc.cancel_customer_order(a['id']),success='Order cancelled.')

    @requires_role('Owner', 'Employee')
    def show_order_lines(self):
        a=self.ask('Order line items',[('id','Order ID',self.selected_id(),'text')],confirm='View')
        if a:
            rows=self.run_action(lambda:self.svc.order_recipes(a['id']),refresh=False)
            if rows is not None:self._records_dialog('Order line items',rows)

    @requires_role('Owner', 'Employee')
    def page_suppliers(self):
        self.section('Suppliers','Contact directory for ingredient deliveries',[
            ('+ New supplier',self.add_supplier),('Receive delivery',self.receive_stock),('Set supplied ingredient',self.supplier_catalogue),
            ('View supplied ingredients',self.view_supplier_ingredients),('Modify supplier details',self.modify_supplier)])
        self.table(self.svc.suppliers(),[('supplierID','Supplier ID'),('name','Name'),('contactInfo','Contact')])

    @requires_role('Owner', 'Employee')
    def view_supplier_ingredients(self):
        selected=self.selected_id()
        if not selected:
            messagebox.showinfo('Select a supplier','Select a supplier row to view its supplied ingredients.',parent=self);return
        win=self.open_record('Suppliers',selected)
        notebook=next(c for c in win.winfo_children() if isinstance(c,ttk.Notebook))
        notebook.select(notebook.tabs()[-1])

    @requires_role('Owner', 'Employee')
    def add_supplier(self):
        a=self.ask('New supplier',[('name','Supplier name','','text'),('contact','Contact information','','text')])
        if a:self.run_action(lambda:self.svc.add_supplier(a['name'],a['contact']),success='Supplier saved.')

    @requires_role('Owner','Employee')
    def modify_supplier(self):
        suppliers=self.svc.suppliers()
        if not suppliers:
            messagebox.showinfo('No suppliers','Add a supplier first.',parent=self);return
        sid=self.selected_id()
        if not sid:
            choices=[f"{r['supplierID']}: {r['name']}" for r in suppliers]
            selected=self.ask('Choose supplier',[('supplier','Supplier',choices[0],'choice',choices)])
            if not selected:return
            sid=selected['supplier'].split(':')[0]
        row=next(r for r in suppliers if str(r['supplierID'])==sid)
        a=self.ask('Modify supplier details',[('name','Supplier name',row['name'],'text'),
                   ('contact','Contact information',row['contactInfo'] or '','text')])
        if a:self.run_action(lambda:self.svc.update_supplier(sid,a['name'],a['contact'],user_id=self.user['userID']),success='Supplier updated.')

    @requires_role('Owner', 'Employee')
    def page_purchases(self):
        actions = [('+ Create purchase order',self.create_purchase),('Receive delivery',self.receive_purchase),
                   ('View order items',self.show_purchase_lines)]
        if self.user['role']=='Owner':
            actions.append(('Approve purchase order',self.approve_purchase))
        self.section('Purchase orders','Supplier purchase orders and outstanding quantities',actions)
        self.table(self.svc.purchase_orders(),[('inventoryOrderID','PO ID'),('status','Status'),
                     ('orderDate','Created'),('itemsCount','Items'),('notes','Notes')], direction='Descending')

    def select_purchase(self,*,open_only=False,pending_only=False):
        rows=self.svc.purchase_orders()
        if open_only:rows=[r for r in rows if r['status'] in ('Confirmed','Partially Received')]
        if pending_only:rows=[r for r in rows if r['status']=='Pending Approval']
        if not rows:
            notice = 'No purchase orders awaiting approval.' if pending_only else (
                'No open purchase orders to receive.' if open_only else 'Create a purchase order first.')
            messagebox.showinfo('No purchase orders',notice,parent=self)
            return None
        choices=[f"{r['inventoryOrderID']}: {r['status']} | {r['notes']}" for r in rows]
        selected=next((v for v in choices if v.split(':')[0]==self.selected_id()),choices[0])
        a=self.ask('Select purchase order',[('order','Purchase order',selected,'choice',choices)],confirm='Open')
        return int(a['order'].split(':')[0]) if a else None

    @requires_role('Owner')
    def approve_purchase(self):
        pid = self.select_purchase(pending_only=True)
        if pid is not None:self.open_record('Purchase orders', pid)

    @requires_role('Owner','Employee')
    def show_purchase_lines(self):
        pid=self.select_purchase()
        if pid is not None:self.open_record('Purchase orders',pid)

    @requires_role('Owner','Employee')
    def receive_purchase(self,pid=None):
        if pid is None:pid=self.select_purchase(open_only=True)
        if pid is None:return
        summary,lines,_=DetailService(self.db_path).purchase(pid)
        if not messagebox.askyesno('Receive purchase order',f'Receive items for PO #{pid} from {summary["supplier"]}?',parent=self):return
        fields=[(str(r['ingredientID']),f"{r['ingredientName']} | Outstanding {r['remaining']:g} {r['unit']}",'0','text') for r in lines if r['remaining']>0]
        fields += [('amount','Invoice amount CAD (optional)','','text'),('reference','Invoice reference (optional)','','text'),
                   ('invoice_date','Invoice date (YYYY-MM-DD, blank = today)','','text')]
        a=self.ask('Record partial or full delivery',fields,'Enter received quantities; leave zero for items not delivered. One invoice covers this receipt.')
        if not a:return
        def receive():
            quantities={r['ingredientID']:a[str(r['ingredientID'])] for r in lines
                if str(r['ingredientID']) in a and float(a[str(r['ingredientID'])])!=0}
            self.svc.receive_delivery(quantities,self.user['userID'],supplier_id=summary.get('supplierID'),
                purchase_order_id=pid,purchase_amount=a['amount'] or None,invoice_reference=a['reference'],
                invoice_date=a.get('invoice_date',''))
        self.run_action(receive,success='Delivery recorded. '+('Purchase posted to accounting.' if a['amount'] else 'No financial Purchase posted: no invoice amount was supplied.'))

    @requires_role('Owner','Employee')
    def create_purchase(self):
        suppliers=self.svc.suppliers();inventory=self.svc.inventory()
        if not inventory:
            messagebox.showinfo('No ingredients','Add ingredients under Inventory before creating a purchase order.',parent=self);return
        choices=['Not assigned']+[f"{r['supplierID']}: {r['name']}" for r in suppliers]
        a=self.ask('Create purchase order',[('supplier','Supplier',choices[0],'choice',choices),('notes','Notes','','text')])
        if a is None:return
        sid=int(a['supplier'].split(':')[0]) if a['supplier']!='Not assigned' else None
        if sid is not None:
            inventory=DetailService(self.db_path).getDetails(sid)[2]
            if not inventory:
                messagebox.showinfo('Supplier catalogue empty','Set supplied ingredients under Suppliers before ordering from this supplier.',parent=self)
                return
        ingredient_choices=['Finish adding']+[f"{r['ingredientID']}: {r['ingredientName']} | {r['quantityOnHand']:g} {r['unit']}"+
            (' [LOW STOCK]' if r['quantityOnHand']<r['reorderLevel'] else '') for r in inventory]
        items={};costs={}
        while True:
            line=self.ask('Purchase order ingredients',[('ingredient','Ingredient / current stock',ingredient_choices[1] if not items else ingredient_choices[0],'choice',ingredient_choices),
                ('quantity','Quantity to order','','text'),('cost','Unit cost CAD (optional)','','text')],
                'Choose Finish adding to review and save. Cancel discards the entire unfinished purchase order.',confirm='Continue')
            if line is None:return
            if line['ingredient']=='Finish adding':break
            try:
                iid=int(line['ingredient'].split(':')[0]);qty=float(line['quantity'])
                from inventory_service import _quantity
                qty=_quantity(qty)
                if iid in items:raise ValueError('This ingredient is already added; finish or cancel and start again to change it.')
                if line['cost']:costs[iid]=_quantity(line['cost'],'Unit cost',zero_ok=True)
                items[iid]=qty
            except ValueError as exc:messagebox.showerror('Invalid purchase line',str(exc),parent=self)
        if not items:return
        if not messagebox.askyesno('Confirm purchase order',f'Create a purchase order with {len(items)} ingredients?',parent=self):return
        sid=int(a['supplier'].split(':')[0]) if a['supplier']!='Not assigned' else None
        notice = ('Purchase order confirmed.' if self.user['role']=='Owner'
                  else 'Purchase order submitted for owner approval.')
        self.run_action(lambda:self.svc.create_purchase_order(
            items,a['notes'],user_id=self.user['userID'],supplier_id=sid,unit_costs=costs),success=notice)

    @requires_role('Owner','Employee')
    def supplier_catalogue(self):
        suppliers=self.svc.suppliers();items=self.svc.inventory()
        if not suppliers or not items:
            messagebox.showinfo('Setup required','Add a supplier and ingredients first.',parent=self);return
        sc=[f"{r['supplierID']}: {r['name']}" for r in suppliers];ic=[f"{r['ingredientID']}: {r['ingredientName']}" for r in items]
        selected=next((v for v in sc if v.split(':')[0]==self.selected_id()),sc[0])
        a=self.ask('Supplier ingredient catalogue',[('supplier','Supplier',selected,'choice',sc),('ingredient','Supplied ingredient',ic[0],'choice',ic)])
        if a:self.run_action(lambda:DetailService(self.db_path).set_catalogue(self.user['userID'],int(a['supplier'].split(':')[0]),int(a['ingredient'].split(':')[0])),success='Supplier catalogue updated.')

    @requires_role('Owner','Employee')
    def open_record(self,kind,ident):
        ident=_ident(ident);detail=DetailService(self.db_path)
        if kind=='Recipes':
            rows,capacity=detail.recipe(ident)
            summary=next(r for r in self.svc.recipes() if r['recipeID']==ident)
            summary['servingsAvailable']=capacity if capacity is not None else 'No ingredient requirements configured'
            tabs=[('Ingredients',rows)]
        elif kind=='Orders':
            summary,lines,loyalty,sales=detail.order(ident)
            tabs=[('Recipes ordered',lines),('Loyalty',loyalty),('Accounting Sale',sales)]
        elif kind=='Purchase orders':
            summary,lines,invoices=detail.purchase(ident);tabs=[('Ingredients ordered',lines),('Recorded invoices',invoices)]
        elif kind=='Suppliers':
            summary,orders,ingredients=detail.getDetails(ident)
            tabs=[('Open purchase orders',[r for r in orders if r['status']!='Received']),
                  ('Closed purchase orders',[r for r in orders if r['status']=='Received']),('Supplied ingredients',ingredients)]
        else:
            summary=next(r for r in self.loyalty.rewards(active_only=False) if r['rewardID']==ident)
            eligible=detail.eligible_customers(ident);summary['eligibleCustomers']=len(eligible)
            tabs=[('Eligible customers',eligible)]
        win=tk.Toplevel(self);win.withdraw();win.title(f'{kind} #{ident}');win.configure(bg=LIGHT)
        center_popup(win,self,*popup_dimensions(self,1000,700))
        footer=tk.Frame(win,bg=LIGHT,height=58)
        footer.pack(side='bottom',fill='x');footer.pack_propagate(False)
        if kind=='Purchase orders' and summary['status']=='Pending Approval' and self.user['role']=='Owner':
            def approve():
                if messagebox.askyesno('Approve purchase order',f'Approve purchase order #{ident} for receiving?',parent=win):
                    win.destroy()
                    self.run_action(lambda: self.svc.approveInventoryOrder(ident,self.user['userID']),
                                    success='Purchase order approved.')
            action_button(footer,'Approve purchase order',approve).pack(side='left',fill='both',expand=True,padx=12,pady=8)
        if kind=='Purchase orders' and summary['status'] in ('Confirmed','Partially Received'):
            def receive():
                win.destroy()
                self.receive_purchase(ident)
            action_button(footer,'Receive delivery',receive).pack(side='left',fill='both',expand=True,padx=12,pady=8)
        action_button(footer,'Close',win.destroy,primary=False).pack(side='right',fill='both',expand=True,padx=12,pady=8)
        notebook=ttk.Notebook(win);notebook.pack(fill='both',expand=True,padx=12,pady=12)
        summary_tab=RoundedFrame(notebook,bg=SURFACE);notebook.add(summary_tab,text='Details')
        content='\n'.join(f'{title_label(k)}: {format_table_value(k,v) if v is not None else "Not recorded"}' for k,v in summary.items())
        text=tk.Text(summary_tab,wrap='word',font=(FONT,11),bg=SURFACE,fg=INK,
                     bd=0,highlightthickness=0,padx=12,pady=10)
        text.insert('1.0',content);text.config(state='disabled');text.pack(fill='both',expand=True)
        # Recipe ingredients and order lines are immediately visible in the details tab.
        if tabs and kind in ('Recipes','Orders','Purchase orders'):
            text.config(height=8);text.pack_configure(expand=False)
            rows=tabs[0][1]
            if rows:self.table(rows,[(k,k) for k in rows[0]],parent=summary_tab,height=6)
        for title,rows in tabs:
            frame=tk.Frame(notebook,bg=LIGHT);notebook.add(frame,text=title_label(title))
            tree=self.table(rows,[(k,k) for k in rows[0]] if rows else [],parent=frame)
            if kind=='Suppliers' and 'purchase orders' in title and tree:
                tree.bind('<Double-1>',lambda e,t=tree:self.open_record('Purchase orders',t.item(t.selection()[0],'values')[0]) if t.selection() else None)
        present_popup(win,self)
        return win

    @requires_role('Owner', 'Employee')
    def page_alerts(self):
        buttons=self.section('Low-stock alerts','Ingredients reaching their reorder thresholds',[
            ('Update alert status',self.update_alert)])
        tree=self.table(self.svc.alerts(active_only=False),[('alertID','Alert ID'),('createdAt','Created At'),
                     ('ingredientName','Ingredient'),('quantityOnHand','On hand'),
                     ('reorderLevel','Reorder at'),('status','Status')])
        selection_action(buttons[0],tree,lambda r:r['status']!='Closed',SECONDARY,ACCENT,INK)

    @requires_role('Owner', 'Employee')
    def update_alert(self):
        a=self.ask('Update alert',[('id','Alert ID',self.selected_id(),'text'),('status','Status','Reviewed',
                         'choice',['Reviewed','Closed'])])
        if a:self.run_action(lambda:self.svc.update_alert(a['id'],a['status']),success='Alert updated.')

    @requires_role('Owner', 'Employee')
    def page_history(self):
        self.section('Inventory activity','Recent inventory adjustments and order stock changes')
        rows=self.svc.transactions()
        cols=[('transactionID','ID'),('transactionDate','Transaction date'),('transactionType','Type'),
              ('ingredientName','Ingredient'),('unit','Unit'),('quantity','Quantity'),('notes','Notes')]
        self.table(rows,cols,sort_by='Transaction date',direction='Descending')

    def details_dialog(self, title, content, parent=None):
        """Scrollable, resizable record-details popup with an always-visible Close."""
        parent = parent or self
        win = tk.Toplevel(parent)
        win.withdraw()
        win.title(title_label(title))
        win.configure(bg=LIGHT)
        win.transient(parent)
        text = str(content)
        width,height = popup_dimensions(parent,700,max(310,120+23*(text.count('\n')+1)))
        center_popup(win,parent,width,height)
        win.minsize(min(width,320),min(height,240))
        tk.Label(win,text=title,bg=LIGHT,fg=INK,font=(FONT,17,'bold'),
                 justify='center',wraplength=width-35).pack(fill='x',padx=15,pady=12)
        footer=tk.Frame(win,bg=LIGHT,padx=18,pady=12)
        footer.pack(fill='x',side='bottom')
        action_button(footer,'Close',win.destroy,primary=False).pack(fill='x')
        area=RoundedFrame(win,bg=SURFACE)
        area.pack(fill='both',expand=True,padx=18,pady=(4,0))
        scroll=AutoScrollbar(area,orient='vertical')
        display=tk.Text(area,wrap='word',bg=SURFACE,fg=INK,font=(FONT,11),
                        bd=0,relief='flat',padx=15,pady=12,yscrollcommand=scroll.set)
        scroll.config(command=display.yview)
        scroll.pack(side='right',fill='y')
        display.pack(side='left',fill='both',expand=True)
        bind_view_wheel(display, scroll)
        display.insert('1.0',text)
        display.config(state='disabled')
        present_popup(win,parent)
        return win

    def _records_dialog(self, title, rows):
        """Scrollable details window; every full value can be opened by double-click."""
        win=tk.Toplevel(self)
        win.withdraw()
        win.title(title_label(title))
        width,height=popup_dimensions(self,1050,690)
        center_popup(win,self,width,height)
        win.minsize(min(width,380),min(height,290))
        win.configure(bg=LIGHT)
        tk.Label(win,text=title_label(title),font=(FONT,17,'bold'),fg=INK,bg=LIGHT,
                 justify='center',wraplength=width-50).pack(fill='x',padx=20,pady=12)
        footer=tk.Frame(win,bg=LIGHT)
        footer.pack(side='bottom',fill='x',padx=20,pady=(4,14))
        action_button(footer,'Close',win.destroy,primary=False).pack(fill='x')
        if not rows:
            tk.Label(win,text='No records found.',bg=LIGHT,fg=MUTED,justify='center').pack(fill='x')
            present_popup(win,self)
            return
        keys=list(rows[0].keys())
        bar=tk.Frame(win,bg=LIGHT)
        bar.pack(fill='x',padx=20,pady=(0,10))
        tk.Label(bar,text='Search records',fg=MUTED,bg=LIGHT).pack(fill='x')
        query=tk.StringVar()
        entry=ttk.Entry(bar,textvariable=query,justify='center',font='ShopDropdownFont',style='Search.TEntry')
        entry.accessible_name='Search'
        entry.pack(fill='x')
        area=tk.Frame(win,bg=LIGHT)
        area.pack(fill='both',expand=True,padx=20,pady=(0,15))
        tree=ttk.Treeview(area,columns=keys,show='headings',style='POS.Treeview')
        preferred = preferred_table_widths(rows, [(key,key) for key in keys])
        for k in keys:
            tree.heading(k,text=title_label(k),anchor='center')
            tree.column(k,width=preferred[k],minwidth=85,
                        anchor='center',stretch=False)
        tree.bind('<Configure>', lambda e: size_table_columns(tree, preferred, e.width))
        tree.bind('<ButtonRelease-1>',lambda e:size_table_columns(tree,preferred,tree.winfo_width()),add='+')
        tree.tag_configure('hover',background=darken_color(SURFACE))
        table_hover(tree)
        vs=AutoScrollbar(area,command=tree.yview,orient='vertical')
        hs=AutoScrollbar(area,command=tree.xview,orient='horizontal')
        tree.configure(yscrollcommand=rounded_scroll(tree,vs),xscrollcommand=rounded_scroll(tree,hs))
        area.columnconfigure(0,weight=1);area.rowconfigure(0,weight=1)
        vs.grid(row=0,column=1,sticky='ns')
        hs.grid(row=1,column=0,sticky='ew')
        tree.grid(row=0,column=0,sticky='nsew')
        bind_view_wheel(tree, bar, vs)
        def update(*_):
            text=query.get().strip().casefold()
            tree.delete(*tree.get_children())
            for row in rows:
                if not text or any(text in str(v).casefold() for v in row.values()):
                    tree.insert('','end',values=[format_table_value(k,row.get(k)) for k in keys])
        def details(_event=None):
            sel=tree.selection()
            if sel:
                values=tree.item(sel[0],'values')
                self.details_dialog('Record details',
                    '\n'.join(f'{title_label(k)}: {values[i]}' for i,k in enumerate(keys)),parent=win)
        tree.bind('<Double-1>',details)
        query.trace_add('write',update)
        update()
        present_popup(win,self)

    def page_profile(self):
        p=self.profile.viewProfile(self.user['userID'])
        self.section('My profile','Update your own personal details; username and role remain protected',[
            ('Edit profile',lambda:self.edit_profile(p))])
        pane=card(self.body,30)
        pane.pack(fill='x')
        tk.Label(pane,text='Profile Information',bg=SURFACE,fg=INK,font=(FONT,12,'bold'),anchor='w').pack(fill='x',pady=(0,12))
        for label,value in [('Full name',p.name),('Username',p.username+'  (read only)'),
                            ('Role',p.role+'  (read only)'),('Email',p.email or 'Not provided'),
                            ('Phone number',p.phone_number or 'Not provided'),
                            ('Date of birth',str(p.date_of_birth or 'Not provided'))]:
            line=tk.Frame(pane,bg=SURFACE,pady=8)
            line.pack(fill='x')
            line.columnconfigure(0,weight=1,uniform='profile')
            line.columnconfigure(1,weight=2,uniform='profile')
            tk.Label(line,text=label,bg=SURFACE,fg=MUTED,font=(FONT,10),
                     justify='left',anchor='w').grid(row=0,column=0,sticky='ew',padx=5)
            tk.Label(line,text=value,bg=SURFACE,fg=INK,font=(FONT,11,'bold'),
                     justify='left',anchor='w',wraplength=470).grid(row=0,column=1,sticky='ew',padx=5)
            tk.Frame(pane,bg=BORDER,height=1).pack(fill='x')

    def edit_profile(self, p):
        a=self.ask('Edit your profile',[('name','Full name',p.name,'text'),
             ('email','Email address (optional)',p.email or '', 'text'),
             ('phoneNumber','Phone number (optional)',p.phone_number or '','text'),
             ('dateOfBirth','Date of birth (YYYY-MM-DD, optional)',str(p.date_of_birth or ''),'text')],
             'Leave an optional field empty to remove it. Cancel discards all changes.')
        if a is None:
            return
        # Full submitted form is validated before any write and prevents partial updates.
        if not messagebox.askyesno('Confirm profile update','Save these profile changes?',parent=self):
            return
        def save():
            updated=self.profile.updateProfile(self.user['userID'],a,expected_version=p.version)
            self.user['name']=updated.name
        self.run_action(save,success='Your profile was updated.')

    @requires_role('Owner')
    def page_users(self):
        self.section('User management','Owner only · accounts and roles',[
             ('+ Create user',self.create_user_admin),('Edit user',self.edit_user_admin),
             ('Activate / deactivate',self.toggle_user),('Reset password',self.reset_user_password),
             ('Change role',self.change_user_role),('View user',self.view_user_admin),
             ('Delete unused account',self.delete_user_admin)])
        self.table(self.users.list_accounts(self.user['userID']),[('userID','User ID'),
                     ('customerID','Customer ID'),('employeeID','Employee ID'),('ownerID','Owner ID'),
                     ('name','Name'),('username','Username'),('role','Role'),('status','Status'),
                     ('loyaltyStatus','Loyalty status'),('pointsBalance','Points balance'),
                     ('email','Email'),('phoneNumber','Phone'),('dateOfBirth','Date of birth'),
                     ('profileID','Profile ID')])

    @requires_role('Owner')
    def create_user_admin(self):
        a=self.ask('New user account',[('name','Name','','text'),('username','Username','','text'),
            ('password','Password','','password'),('role','Role','Customer','choice',['Customer','Employee','Owner']),
            ('email','Email (optional)','','text'),('phone','Phone (optional)','','text'),
            ('dob','DOB (YYYY-MM-DD, optional)','','text')])
        if a:self.run_action(lambda:self.users.create_account(self.user['userID'],a['name'],a['username'],a['password'],
              a['role'],email=a['email'] or None,phone_number=a['phone'] or None,
              date_of_birth=a['dob'] or None),success='New user created.')

    @requires_role('Owner')
    def edit_user_admin(self):
        a=self.ask('Select user to edit',[('id','User ID',self.selected_id(),'text')],confirm='Load')
        if not a:return
        current=self.run_action(lambda:self.users.get_account(self.user['userID'],a['id']),refresh=False)
        if current is None:return
        fields=[(k,label,current.get(k) or '','text') for k,label in [
            ('name','Full name'),('username','Username'),('email','Email (optional)'),
            ('phoneNumber','Phone (optional)'),('dateOfBirth','DOB (YYYY-MM-DD, optional)')]]
        changes=self.ask('Edit user',fields,'Leave an optional field empty to clear it. Cancel discards changes.')
        if changes and messagebox.askyesno('Confirm update','Save these account and profile changes?',parent=self):
            self.run_action(lambda:self.users.edit_account(self.user['userID'],a['id'],changes),success='User updated.')

    @requires_role('Owner')
    def delete_user_admin(self):
        a=self.ask('Delete unused account',[('id','User ID',self.selected_id(),'text')],
            'Accounts linked to business history cannot be deleted. Disable them instead.',confirm='Review')
        if not a:return
        current=self.run_action(lambda:self.users.get_account(self.user['userID'],a['id']),refresh=False)
        if current is not None and messagebox.askyesno('Permanently delete account',
            f"Delete {current['name']} (@{current['username']})? This cannot be undone.",parent=self):
            self.run_action(lambda:self.users.delete_account(self.user['userID'],a['id']),success='Unused account deleted.')

    @requires_role('Owner')
    def toggle_user(self):
        a=self.ask('Account status',[('id','User ID',self.selected_id(),'text'),('state','Set account','Inactive','choice',['Active','Inactive'])])
        if a:self.run_action(lambda:self.users.set_active(self.user['userID'],int(a['id']),a['state']=='Active'),success='Account status updated.')

    @requires_role('Owner')
    def change_user_role(self):
        a=self.ask('Change user role',[('id','User ID',self.selected_id(),'text'),
            ('role','New role','Customer','choice',['Customer','Employee','Owner'])],
            'Customer accounts with loyalty history cannot change role; use disable instead.')
        if a and messagebox.askyesno('Change role','Confirm this role change?',parent=self):
            self.run_action(lambda:self.users.change_role(self.user['userID'],int(a['id']),a['role']),success='Role changed.')

    @requires_role('Owner')
    def view_user_admin(self):
        a=self.ask('View user account',[('id','User ID',self.selected_id(),'text')],confirm='View')
        if a:
            data=self.run_action(lambda:self.users.get_account(self.user['userID'],int(a['id'])),refresh=False)
            if data is not None:
                role=data['role']
                # Each subtype has its own identifier. Do not confuse Employee ID
                # with Customer ID (which is used only by orders/loyalty).
                visible={k:v for k,v in data.items() if k not in ('customerID','employeeID','ownerID')}
                if role=='Employee':visible['Employee ID']=data.get('employeeID')
                elif role=='Owner':visible['Owner ID']=data.get('ownerID')
                elif role=='Customer':visible['Customer ID']=data.get('customerID')
                lines='\n'.join(f'{title_label(k)}: {v if v is not None else "(not set)"}' for k,v in visible.items())
                self.details_dialog('User details',lines)

    @requires_role('Owner')
    def reset_user_password(self):
        a=self.ask('Reset user password',[('id','User ID',self.selected_id(),'text'),('pw','New password','','password')])
        if a:self.run_action(lambda:self.users.reset_password(self.user['userID'],int(a['id']),a['pw']),success='Password reset.')

    @requires_role('Owner')
    def page_demo(self):
        self.section('Demo data & backups',
            'Owner-only tools. Demo data is imported only after confirmation.')
        choices=[
            ('Load complete demo', 'All sample workflows, fictional customer histories, employees, payroll, feedback and profitable sales. A safety backup is created.', self.import_complete_demo),
            ('Load 8 sample users',
             'Import eight fictional accounts and profiles. Existing users are preserved.',
             self.import_samples),
            ('Load sample restaurant data',
             'Example ingredients, recipes, suppliers and orders.',self.import_shop_demo),
            ('Load accounting demo',
             'Ten sample bookkeeping entries, including a repeated invoice reference to practice reconciliation.',
             self.import_accounting_demo),
            ('Load sales trend history',
             'Optional historical sales and stock usage. Load restaurant data first.',
             lambda:self.import_aux_demo('trend')),
            ('Load sample payroll',
             'Optional fictional payroll example for testing calculations.',
             lambda:self.import_aux_demo('payroll')),
            ('Back up database',
             'Save a consistent SQLite copy before adding sample transactions.',
             self.backup_database),
        ]
        for title,summary,handler in choices:
            pane=card(self.body,14)
            pane.pack(fill='x',pady=5)
            tk.Label(pane,text=title,bg=SURFACE,fg=INK,font=(FONT,12,'bold'),
                     justify='center').pack(fill='x')
            label=tk.Label(pane,text=summary,bg=SURFACE,fg=MUTED,font=(FONT,9),justify='center')
            label.pack(fill='x',pady=5)
            pane.bind('<Configure>',lambda e,w=label:w.configure(wraplength=max(180,e.width-35)))
            action_button(pane,'Run '+title,handler,small=True).pack(fill='x',padx=20,pady=(4,0))
        self.section('Reset and restore','These actions replace the entire active database.',[
            ('Restore backup',self.restore_gui),('Reset business data',lambda:self.reset_gui(False)),
            ('Factory reset',lambda:self.reset_gui(True))])

    def _reload_after_replace(self):
        path=self.db_path
        self.svc=InventoryService(path);self.profile=ProfileService(path)
        self.users=UserManagementService(path);self.loyalty=LoyaltyService(path)
        self.accounting=AccountingLedger(path);self.payroll=PayrollService(path)
        self.feedback=FeedbackService(path);self.appearance=ThemePreferences(path)
        self.preferences=DesktopPreferences(path)
        self.show_auth()

    @requires_role('Owner')
    def import_complete_demo(self):
        if not messagebox.askyesno('Complete fictional dataset',
            'Add sample data across all modules? Existing records are retained and backed up. Close other sessions first.',parent=self):return
        if not self._verify_owner():return
        def load():
            self._close_page_reader()
            result=load_complete_demo(self.svc,self.user['userID'])
            self.show_success('Already loaded; no duplicates added.' if result['already_loaded'] else
                'Complete fictional data loaded. Safety backup: '+result['backup'])
        self.run_action(load)

    @requires_role('Owner')
    def reset_gui(self,factory=False):
        a=self.ask('Confirm database reset',[('confirm','Type RESET to replace all business data','','text')],
            'A full safety backup will be created. '+('All accounts will also be removed.' if factory else 'Login accounts and profiles will be retained.'))
        if not a or a['confirm']!='RESET':return
        if not self._verify_owner():return
        def reset():
            self._close_page_reader()
            backup=reset_database(self.svc,self.user['userID'],with_demo=False,preserve_accounts=not factory)
            self._reload_after_replace()
            self.show_success(f'Reset complete. Safety backup: {backup}\nSign in again or set up the first Owner.')
        self.run_action(reset,refresh=False)

    @requires_role('Owner')
    def restore_gui(self):
        backups=list_backups(self.svc)
        if not backups:
            messagebox.showinfo('No backups','Create a backup before restoring.',parent=self);return
        choices=[p.name for p in backups]
        a=self.ask('Restore backup',[('backup','Backup',choices[0],'choice',choices),
            ('confirm','Type RESTORE to replace the entire database','','text')],
            'Accounts and records will return to the selected backup. Current data is backed up first.')
        if not a or a['confirm']!='RESTORE':return
        if not self._verify_owner():return
        def restore():
            selected=next(p for p in backups if p.name==a['backup'])
            self._close_page_reader()
            backup=restore_database(self.svc,self.user['userID'],selected)
            self._reload_after_replace()
            self.show_success(f'Restore complete. Current data was backed up to {backup}. Sign in using the restored accounts.')
        self.run_action(restore,refresh=False)

    @requires_role('Owner')
    def import_accounting_demo(self):
        """Use the existing business-layer demo importer; never insert on startup."""
        if not messagebox.askyesno('Load accounting demo',
          'Add ten fictional accounting entries? This is optional and can be imported once.\n'
          'It includes a duplicate invoice reference to test reconciliation.',parent=self):
            return
        if not self._verify_owner():return
        outcome=self.run_action(lambda:populate_accounting_activity(self.svc,self.user['userID']),
                                refresh=False)
        if outcome is not None:
            self.show_success(
                f"Created {outcome['manual_transactions']} sample ledger entries.\n"
                'Open Accounting to filter, sort, and reconcile them.')
            self.show_page(self.current_page)

    @requires_role('Owner')
    def import_aux_demo(self,which):
        labels={'trend':('sales trend history',populate_trend_history),
                'payroll':('sample payroll',populate_payroll_activity)}
        title,func=labels[which]
        if messagebox.askyesno('Load demo data',f'Load {title}?',parent=self) and self._verify_owner():
            self.run_action(lambda:func(self.svc,self.user['userID']),success=title.capitalize()+' loaded.')

    @requires_role('Owner')
    def _verify_owner(self):
        a=self.ask('Confirm owner password',[('password','Your current password','','password')],
                   'Sensitive demo actions require reauthentication.',confirm='Verify')
        if a is None:
            return False
        try:
            check=self.svc.login(self.user['username'],a['password'])
            return check['role']=='Owner' and check['userID']==self.user['userID']
        except InventoryError:
            messagebox.showerror('Verification failed','Incorrect Owner password.',parent=self)
            return False

    @requires_role('Owner')
    def import_samples(self):
        if messagebox.askyesno('Load demo users','Import eight fictional sample users and profiles?',parent=self):
            if self._verify_owner():
                result=self.run_action(lambda:load_sample_users(self.svc,self.user['userID']),refresh=False)
                if result is not None:
                    self.show_success(f"Created {result['created']} users; {result['already_present']} already existed.")
                    self.show_page('Demo & backups')

    @requires_role('Owner')
    def import_shop_demo(self):
        if messagebox.askyesno('Load sample restaurant','Populate demonstration ingredients, orders and recipes?',parent=self):
            self.run_action(lambda:self.svc.load_demo_data(self.user['userID']),success='Sample restaurant data loaded.')

    @requires_role('Owner')
    def backup_database(self):
        path=self.run_action(lambda:backup_database(self.svc),refresh=False)
        if path is not None:self.show_success(f'Backup stored at:\n{path}')

    def page_loyalty(self):
        self.section('Loyalty rewards','Earn 10 points per $1 CAD · Redeem $5 off for 1,000 points')
        if self.user['role']=='Customer':
            self.customer_loyalty()
        else:
            self.staff_loyalty()

    @requires_role('Customer')
    def customer_loyalty(self):
        cid=self.loyalty.customer_id_for_user(self.user['userID'])
        try:
            info=self.loyalty.view_loyalty_details(cid)
        except AccountNotFoundError:
            pane=card(self.body,28)
            pane.pack(fill='x')
            tk.Label(pane,text='You are not enrolled yet.',fg=INK,bg=SURFACE,
                     font=(FONT,17,'bold'),anchor='center',justify='center').pack(fill='x')
            tk.Label(pane,text='Join to earn points and view available rewards.',fg=MUTED,bg=SURFACE,justify='center').pack(fill='x',pady=(9,18))
            action_button(pane,'Join loyalty program',lambda:self.run_action(
                lambda:self.loyalty.enroll_existing_customer(self.user['userID'],self.user['userID']),
                success='Welcome to the loyalty program!')).pack(fill='x')
            return
        summary=tk.Frame(self.body,bg=LIGHT)
        summary.pack(fill='x',pady=(0,18))
        self.display_card(summary,'Your balance',f"{info['account']['pointsBalance']:,} pts",'Earn 10 points per $1')
        self.display_card(summary,'Membership',info['account']['status'],'Discounts at checkout')
        self.section('Available rewards','A staff member confirms redemptions against a completed order')
        self.table(info['rewards'],[('name','Reward'),('pointsCost','Points'),
                                   ('discountAmount','CAD off'),('affordable','Can redeem')],height=4)
        # Table fills remaining space, so history is accessible in a separate window.
        action_button(self.body,'View my loyalty history',lambda:self._records_dialog('Loyalty history',
                      self.loyalty.transaction_history(cid)),small=True,primary=False).pack(fill='x',pady=12)

    @requires_role('Owner', 'Employee')
    def staff_loyalty(self):
        actions=[('Customer directory',self.list_customers),('View customer',self.view_customer_loyalty),('Find customer',self.find_customer),('Enroll customer',self.enroll_customer),
                 ('Record purchase points / reward',self.record_loyalty),('Register walk-in',self.register_walkin)]
        if self.user['role']=='Owner':
            actions += [('+ Create reward',self.create_reward),('Activate / deactivate reward',self.toggle_reward),
                        ('Suspend loyalty account',self.suspend_loyalty),('Loyalty report',self.loyalty_report)]
            actions[0],actions[6]=actions[6],actions[0]
        self.section('Loyalty account actions',
                     'View, register or update customers using the options below.',actions)
        self.table(self.loyalty.rewards(active_only=False),[('rewardID','Reward ID'),('name','Reward'),
                ('pointsCost','Points'),('discountAmount','CAD off'),('isActive','Reward Active')],height=6)

    @requires_role('Owner', 'Employee')
    def register_walkin(self):
        a=self.ask('Register walk-in loyalty customer',[('name','Name','','text'),('email','Email (optional)','','text'),
                ('phone','Phone (optional)','','text'),('username','Username (blank = generate)','','text'),
                ('password','Password (blank = generate temporary password)','','password')],
                'Provide an email or phone. Login credentials will be displayed once after creation.')
        if a:
            def register():
                result=self.loyalty.register(self.user['userID'],a['name'],
                    email=a['email'] or None,phone_number=a['phone'] or None,
                    username=a['username'] or None,password=a['password'] or None)
                credentials=(
                    f"Customer ID: {result['customerID']}\nUser ID: {result['userID']}\n"
                    f"Username: {result['username']}\nPassword: {result['initialPassword']}\n\n"
                    'Give these credentials to the customer. The password will not be shown again.')
                def view_credentials():
                    self.details_dialog('Walk-in credentials',credentials)
                    self.show_success('Walk-in account created. Credentials have been shown.')
                self.show_success('Walk-in account created. View the credentials before dismissing this confirmation.',
                    details=view_credentials,detail_label='View Credentials')
            self.run_action(register)

    @requires_role('Owner', 'Employee')
    def list_customers(self):
        rows=self.run_action(lambda:self.loyalty.list_customers(self.user['userID']),refresh=False)
        if rows is not None:
            self._records_dialog('Customers - use User ID in all forms',rows)

    @requires_role('Owner', 'Employee')
    def enroll_customer(self):
        a=self.ask('Enroll an existing Customer',[('id','Customer User ID','','text')],
                   'Enter the User ID of an existing Customer, not their Customer ID.')
        if a:self.run_action(lambda:self.loyalty.enroll_existing_customer(int(a['id']),self.user['userID']),success='Customer enrolled.')

    @requires_role('Owner', 'Employee')
    def find_customer(self):
        a=self.ask('Find Customer',[('query','Exact email or phone number','','text')],confirm='Search')
        if a:
            result=self.run_action(lambda:self.loyalty.find_customers(self.user['userID'],a['query']),refresh=False)
            if result is not None:self._records_dialog('Matching customers',result)

    @requires_role('Owner')
    def suspend_loyalty(self):
        a=self.ask('Loyalty account status',[('id','Customer User ID','','text'),
          ('status','Status','Suspended','choice',['Suspended','Active'])])
        if a:self.run_action(lambda:self.loyalty.set_loyalty_account_status(self.user['userID'],role_id(self.db_path,a['id'],'Customer'),a['status']),
                 success='Loyalty account status updated.')

    @requires_role('Owner', 'Employee')
    def view_customer_loyalty(self):
        a=self.ask('View loyalty account',[('id','Customer User ID','','text')],confirm='View')
        if a:
            info=self.run_action(lambda:self.loyalty.view_loyalty_details(role_id(self.db_path,a['id'],'Customer')),refresh=False)
            if info is not None:
                acc=info['account']
                messagebox.showinfo('Customer balance',f"{acc['name']}\nBalance: {acc['pointsBalance']:,} points\nStatus: {acc['status']}",parent=self)
                self._records_dialog('Loyalty transaction history',info['transactions'])

    @requires_role('Owner', 'Employee')
    def record_loyalty(self):
        a=self.ask('Process completed order loyalty',[('cid','Customer User ID','','text'),
                  ('order','COMPLETED order ID','','text'),('reward','Reward ID (optional)','','text'),
                  ('eligible','Eligible CAD amount (blank = order amount)','','text')],
                  'Requires a completed order. Apply reward discounts at checkout before recording payment.',confirm='Preview')
        if a:
            def quote():
                cid,oid=role_id(self.db_path,a['cid'],'Customer'),int(a['order'])
                reward=int(a['reward']) if a['reward'] else None
                amount=a['eligible'] if a['eligible'] else None
                p=self.loyalty.preview_purchase(cid,oid,reward_id=reward,eligible_amount=amount)
                msg=(f'Order: {money(p.purchase_amount)}\nEligible: {money(p.eligible_amount)}\n'
                     f'Discount: {money(p.discount_amount)}\nAmount after discount: {money(p.final_amount)}\n\n'
                     f'Points: {p.previous_balance} − {p.points_redeemed} + {p.points_earned} = {p.new_balance}\n\n'
                     'Customer and employee confirm this loyalty transaction?')
                if not messagebox.askyesno('Confirm loyalty transaction',msg,parent=self):
                    return
                if reward is None:
                    t=self.loyalty.process_eligible_purchase(self.user['userID'],cid,oid,eligible_amount=amount)
                else:
                    t=self.loyalty.processRedemption(self.user['userID'],cid,oid,reward,eligible_amount=amount)
                self.show_page(self.current_page)
                receipt=self.loyalty.generate_receipt(t['loyaltyTransactionID'])
                self.show_success('Loyalty points and the net Sale were saved.',
                    details=lambda:self.details_dialog('Loyalty receipt',receipt),detail_label='View Receipt')
            self.run_action(quote,refresh=False)

    @requires_role('Owner')
    def loyalty_report(self):
        end = date.today()
        form = self.ask('Loyalty report', [
            ('start','Start date (YYYY-MM-DD)',end.replace(day=1).isoformat(),'text'),
            ('end','End date (YYYY-MM-DD)',end.isoformat(),'text')],confirm='View summary')
        if not form:return
        report = self.run_action(lambda: self.loyalty.viewLoyaltyReports(
            self.user['userID'],form['start'],form['end']),refresh=False)
        if report is None:return
        lines = [f"{form['start']} to {form['end']}",
                 f"Customers with activity: {report['activeCustomers']:,}",
                 f"Points earned: {report['pointsEarned']:,}",
                 f"Points redeemed: {report['pointsRedeemed']:,}",
                 f"Discounts applied: {money(report['discounts'])}", '',
                 'Redemptions by reward']
        lines.extend(f"{row['name']} (#{row['rewardID']}): {row['redemptions']:,}"
                     for row in report['rewards'])
        if not report['rewards']:lines.append('No redemptions in this period.')
        self.details_dialog('Loyalty report','\n'.join(lines))

    @requires_role('Owner')
    def create_reward(self):
        a=self.ask('Create reward',[('name','Reward name','','text'),('points','Points needed','','text'),
                 ('discount','Discount CAD','','text')])
        if a:self.run_action(lambda:self.loyalty.create_reward(self.user['userID'],a['name'],a['points'],a['discount']),success='Reward created.')

    @requires_role('Owner')
    def toggle_reward(self):
        a=self.ask('Set reward availability',[('id','Reward ID','','text'),
                   ('active','Reward Active','Yes','choice',['Yes','No'])])
        if a:self.run_action(lambda:self.loyalty.set_reward_active(self.user['userID'],int(a['id']),a['active']=='Yes'),success='Reward updated.')


    @requires_role('Owner')
    def page_accounting(self):
        summary=self.accounting.calculateSummary().displaySummary()
        self.section('Accounting ledger','Internal bookkeeping — not a bank/payment gateway',[
            ('+ New entry',self.accounting_add),('Edit selected',self.accounting_edit),
            ('Reconcile',self.accounting_reconcile),('Discrepancies',self.accounting_discrepancies),
            ('Review historical order sales',self.accounting_sync_orders),('Reconciliation history',self.accounting_history)])
        cards=tk.Frame(self.body,bg=LIGHT)
        cards.pack(fill='x',pady=(0,14))
        self.display_card(cards,'Revenue',money(summary['totalSales']))
        self.display_card(cards,'Expenses',money(summary['totalExpenses']+summary['totalPurchases']))
        self.display_card(cards,'Balance',money(summary['balance']),'Internal ledger only')
        self.table(self.accounting.getTransactions(),[
            ('transactionID','ID'),('transactionDate','Date'),('transactionType','Type'),
            ('description','Description'),('reference','Reference'),('amount','CAD'),('source','Origin')],height=10,sort_by='Date',direction='Descending')

    @requires_role('Owner')
    def accounting_add(self):
        a=self.ask('Record accounting transaction',[
            ('type','Type','Expense','choice',['Sale','Purchase','Expense','Inventory Adjustment']),
            ('date','Date (YYYY-MM-DD)',date.today().isoformat(),'text'),
            ('description','Description','','text'),('reference','Reference (optional)','','text'),
            ('amount','Amount CAD','','text')],
            'A manual entry is not a payment or a payroll transaction.')
        if a and messagebox.askyesno('Confirm transaction','Save this manual ledger entry?',parent=self):
            self.run_action(lambda:self.accounting.addTransaction(AccountingTransaction(None,a['type'],a['date'],
                           a['description'],a['reference'],float(a['amount']))),success='Entry recorded.')

    @requires_role('Owner')
    def accounting_edit(self):
        a=self.ask('Edit manual ledger entry',[('id','Transaction ID',self.selected_id(),'text')],confirm='Load')
        if not a:return
        result=self.run_action(lambda:next((r for r in self.accounting.getTransactions()
                                    if r['transactionID']==int(a['id'])),None),refresh=False)
        if result is None:
            messagebox.showerror('Not found','No such transaction.',parent=self)
            return
        a=self.ask('Update accounting entry',[
            ('type','Type',result['transactionType'],'choice',['Sale','Purchase','Expense','Inventory Adjustment']),
            ('date','Date',result['transactionDate'],'text'),
            ('description','Description',result['description'],'text'),
            ('reference','Reference',result['reference'] or '','text'),
            ('amount','Amount CAD',result['amount'],'text')],
            'Linked order / payroll / delivery entries cannot be manually changed.')
        if a and messagebox.askyesno('Confirm update','Save accounting changes?',parent=self):
            self.run_action(lambda:self.accounting.updateTransaction(AccountingTransaction(result['transactionID'],
                a['type'],a['date'],a['description'],a['reference'],float(a['amount']))),success='Entry updated.')

    @requires_role('Owner')
    def accounting_reconcile(self):
        def perform():
            result=self.accounting.reconcile_with_report()
            self.show_success(
                f"Reviewed {result['transactionCount']} transactions.\n"
                f"New flags: {result['newFlags']}\nCleared flags: {result['clearedFlags']}\n"
                f"Open discrepancies: {result['flaggedCount']}\n"
                + ('No flags changed.' if result['newFlags']==0 and result['clearedFlags']==0 else ''))
        self.run_action(perform)

    @requires_role('Owner')
    def accounting_history(self):
        rows=self.run_action(self.accounting.getReconciliationLog,refresh=False)
        if rows is not None:self._records_dialog('Reconciliation history',rows)

    def record_browser(self,title,rows,choose,action_label,*,allow_id=False):
        win=tk.Toplevel(self);win.withdraw();win.title(title_label(title));win.configure(bg=LIGHT)
        center_popup(win,self,*popup_dimensions(self,1100,720))
        tk.Label(win,text=title,bg=LIGHT,fg=INK,font=(FONT,16,'bold')).pack(fill='x',pady=12)
        self._mount_notice(win,mode='popup',local=True)
        tree=self.table(rows,[(k,k) for k in rows[0]] if rows else [],parent=win)
        identity=tk.StringVar()
        if allow_id:
            tk.Label(win,text='Select a row above or enter its Order ID below',bg=LIGHT,fg=MUTED).pack(fill='x')
            entry=ttk.Entry(win,textvariable=identity,justify='center',font='ShopDropdownFont',style='Search.TEntry')
            entry.pack(fill='x',padx=20)
            if tree:bind_view_wheel(tree, entry)
        def perform():
            if not self._authorize(('Owner',)):return
            raw=identity.get().strip()
            if not raw and tree and tree.selection():raw=tree.item(tree.selection()[0],'values')[0]
            def act():
                ident=_ident(raw,'Selected record ID')
                record=next((r for r in rows if r[next(iter(r))]==ident),None)
                if not record:raise ValueError('Select a record shown in this window first.')
                if choose(record):
                    rows.remove(record)
                    tree.dataset.remove(record);tree.redraw()
                    identity.set('')
                    self.show_success('Order Sale posted.' if allow_id else 'Discrepancy resolved.',parent=win)
            self.run_action(act,refresh=False)
        def close():
            win.destroy()
            if self.user:self.show_page(self.current_page)
        footer=tk.Frame(win,bg=LIGHT);footer.pack(side='bottom',fill='x',padx=16,pady=12)
        footer.columnconfigure((0,1),weight=1,uniform='browser')
        button=action_button(footer,action_label,perform)
        button.grid(row=0,column=0,sticky='ew',padx=(0,4))
        action_button(footer,'Close',close,primary=False).grid(row=0,column=1,sticky='ew',padx=(4,0))
        if not allow_id:selection_action(button,tree,lambda r:r.get('status')=='Flagged',SECONDARY,ACCENT,INK)
        win.protocol('WM_DELETE_WINDOW',close)
        present_popup(win,self)
        return win,perform

    @requires_role('Owner')
    def accounting_discrepancies(self):
        rows=self.accounting.getDiscrepancies(status='Flagged')
        def resolve(record):
            if not messagebox.askyesno('Resolve discrepancy','Mark this investigated discrepancy as resolved?',parent=self):return False
            self.accounting.resolveDiscrepancy(record['discrepancyID']);return True
        return self.record_browser('Current accounting discrepancies',rows,resolve,'Resolve selected discrepancy')

    @requires_role('Owner')
    def accounting_sync_orders(self):
        pending=self.accounting.pending_completed_orders()
        def post(record):
            if not messagebox.askyesno('Review historical order sale',
                f"Post order #{record['orderID']} as a Sale of {money(record['paidAmount'])}?\n"
                'Check manual Sales first to avoid counting the same revenue twice.',parent=self):return False
            self.accounting.sync_completed_orders(allow_with_manual_sales=True,order_ids={record['orderID']})
            return True
        return self.record_browser('Review historical order sales | check manual Sales before posting',pending,post,'Post selected order Sale',allow_id=True)

    @requires_role('Owner')
    def page_payroll(self):
        self.section('Payroll','Owner only · sample rates/deductions, not statutory pay advice',[
            ('+ New pay period',self.payroll_open),('Enter hours',self.payroll_hours),
            ('Hourly rates',self.payroll_rates),('Calculate',self.payroll_calculate),
            ('Approve',self.payroll_approve),('Mark paid',self.payroll_pay),('Pay stubs',self.payroll_stubs),
            ('Remove employee',self.payroll_remove),('View payroll entries',self.payroll_entries)])
        rows=self.payroll.payrolls(self.user['userID'])
        for row in rows:
            if row.get('payTime'):row['payDate']=row['payDate']+'T'+row['payTime']
        self.table(rows,[
            ('payrollID','ID'),('payDate','Pay date'),('status','Status'),
            ('totalAmount','Total CAD'),('employees','Employees'),('accountingTransactionID','Ledger ID')],height=12)

    @requires_role('Owner')
    def payroll_open(self):
        a=self.ask('Open payroll period',[('date','Pay date YYYY-MM-DD',date.today().isoformat(),'text')])
        if a:self.run_action(lambda:self.payroll.open_payroll(self.user['userID'],a['date']),success='Payroll period opened.')

    @requires_role('Owner')
    def payroll_rates(self):
        employees=self.run_action(lambda:self.payroll.employees(self.user['userID']),refresh=False)
        if employees is None:return
        if not employees:
            messagebox.showinfo('No employees',
                'Create an active Employee account under Users before setting an hourly rate.',parent=self)
            return
        self._records_dialog('Employee rates',sorted([{'userID':user_id_for_role(self.db_path,e.employeeID,'Employee'),**asdict(e)} for e in employees],key=lambda e:e['userID']))
        a=self.ask('Set hourly rate (optional)',[('id','Employee User ID','','text'),('rate','Hourly rate CAD','','text')])
        if a and a['id']:
            self.run_action(lambda:self.payroll.set_hourly_rate(self.user['userID'],role_id(self.db_path,a['id'],'Employee'),a['rate']),success='Hourly rate saved.')

    @requires_role('Owner')
    def payroll_hours(self):
        pid=self._payroll_id('Select draft payroll',draft=True)
        if pid is None:return
        employees=self.run_action(lambda:self.payroll.employees(self.user['userID']),refresh=False)
        if employees is None:return
        eligible=[e for e in employees if e.hourlyRate > 0]
        if not eligible:
            messagebox.showinfo('No eligible employees',
                'Create an active Employee under Users and set a positive hourly rate under Payroll → Hourly rates.',parent=self)
            return
        choices=[f"{user_id_for_role(self.db_path,e.employeeID,'Employee')}: {e.name} ({money(e.hourlyRate)}/hour)" for e in sorted(eligible,key=lambda e:(e.name.casefold(),e.employeeID))]
        def validate(values):
            from payroll import PayrollEntry
            PayrollEntry(None,role_id(self.db_path,values['employee'].split(':')[0],'Employee'),values['hours'],values['overtime'])
        a=self.ask('Enter or correct hours',[
                    ('employee','Employee',choices[0],'choice',choices),('hours','Regular hours','','text'),
                    ('overtime','Overtime hours','0','text')],
                    'Add employees to the list, then Save commits all hours together. Cancel discards the list.',batch=validate)
        if a:
            rows=a if isinstance(a,list) else [a]
            self.run_action(lambda:self.payroll.enter_hours_batch(self.user['userID'],pid,
                [(role_id(self.db_path,r['employee'].split(':')[0],'Employee'),r['hours'],r['overtime']) for r in rows]),success='Hours saved.')

    @requires_role('Owner')
    def payroll_remove(self):
        pid=self._payroll_id('Select draft payroll',draft=True)
        if pid is None:return
        a=self.ask('Remove employee from draft payroll',[
                  ('employee','Employee User ID','','text')],confirm='Remove')
        if a and messagebox.askyesno('Confirm','Remove this payroll entry?',parent=self):
            self.run_action(lambda:self.payroll.remove_employee(self.user['userID'],pid,
                            role_id(self.db_path,a['employee'],'Employee')),success='Payroll entry removed.')

    def _payroll_id(self,title,*,draft=False):
        a=self.ask(title,[('id','Payroll ID',self.selected_id(),'text')],confirm='Continue')
        if not a or not a['id']:return None
        def select():
            payroll=self.payroll.get_payroll(self.user['userID'],_ident(a['id'],'Payroll ID'))
            if draft and payroll.status!='Draft':
                raise ValueError(f'This payroll is {payroll.status}; only Draft payrolls can be changed.')
            return payroll.payrollID
        return self.run_action(select,refresh=False)

    @requires_role('Owner')
    def payroll_entries(self):
        pid=self._payroll_id('Review payroll entries')
        if pid is None:return
        payroll=self.run_action(lambda:self.payroll.get_payroll(self.user['userID'],pid),refresh=False)
        if payroll is not None:
            names={r['employeeID']:r['name'] for r in DetailService(self.db_path).rows('SELECT e.employeeID,u.name FROM Employee e JOIN "User" u ON u.userID=e.userID')}
            self._records_dialog(f'Payroll #{pid} — {payroll.status}',[{'userID':user_id_for_role(self.db_path,e.employeeID,'Employee'),'employeeID':e.employeeID,'employeeName':names.get(e.employeeID,'Not recorded'),**{k:v for k,v in asdict(e).items() if k!='employeeID'}} for e in payroll.entries])

    @requires_role('Owner')
    def payroll_calculate(self):
        pid=self._payroll_id('Validate and calculate payroll',draft=True)
        if pid is None:return
        def compute():
            issues=self.payroll.check_hours(self.user['userID'],pid)
            if issues:raise ValueError('Correct hours first:\n'+'\n'.join(issues))
            calculation=self.payroll.calculate(self.user['userID'],pid)
            self.show_success(f'Payroll calculated. Total pay: {money(calculation.totalAmount)}\nReview and approve separately.')
        self.run_action(compute)

    @requires_role('Owner')
    def payroll_approve(self):
        pid=self._payroll_id('Approve payroll',draft=True)
        if pid is not None and messagebox.askyesno('Approve payroll','Approve these calculated amounts?',parent=self):
            self.run_action(lambda:self.payroll.approvePayroll(self.user['userID'],pid),success='Payroll approved.')

    @requires_role('Owner')
    def payroll_pay(self):
        pid=self._payroll_id('Record paid payroll')
        if pid is not None and messagebox.askyesno('Record payroll expense',
             'Confirm the Owner has paid staff outside this application? This creates a ledger expense; it does not send money.',parent=self):
            self.run_action(lambda:self.payroll.record_expense(self.user['userID'],pid),
                            success='Payroll marked paid and expense recorded.')

    @requires_role('Owner')
    def payroll_stubs(self):
        pid=self._payroll_id('View employee pay stubs')
        if pid is None:return
        stubs=self.run_action(lambda:self.payroll.pay_stubs(self.user['userID'],pid),refresh=False)
        if stubs is not None:self.details_dialog('Pay stubs','\n\n'.join(stubs))

    def page_feedback(self):
        uid=self.user['userID']
        if self.user['role']=='Customer':
            self.section('My feedback','Tell the restaurant about your order or service',[
                ('+ Submit feedback',self.feedback_submit)])
            rows=[asdict(f) for f in self.feedback.view_submitted_feedback(uid)]
        else:
            buttons=self.section('Customer feedback','Review customer submissions',[
                ('Mark reviewed',self.feedback_review),('View details',self.feedback_details)])
            rows=[asdict(f) for f in self.feedback.view_feedback(uid)]
        tree=self.table(rows,[('feedbackID','ID'),('customerUsername','Customer'),
             ('rating','Rating'),('feedbackText','Feedback'),('submissionDate','Submitted'),('status','Status')])
        if self.user['role']!='Customer':
            selection_action(buttons[0],tree,lambda r:r['status']=='Submitted',SECONDARY,ACCENT,INK)

    @requires_role('Customer')
    def feedback_submit(self):
        a=self.ask('Submit feedback',[('rating','Rating (1-5; optional)','','text'),
                    ('text','Your feedback','','text')],
                    'Feedback is stored for employee and owner review.')
        if a:self.run_action(lambda:self.feedback.submitFeedback(self.user['userID'],a['text'],
                 int(a['rating']) if a['rating'] else None),success='Thank you! Feedback submitted.')

    @requires_role('Owner', 'Employee')
    def feedback_review(self):
        a=self.ask('Mark feedback reviewed',[('id','Feedback ID',self.selected_id(),'text')],confirm='Review')
        if a:self.run_action(lambda:self.feedback.reviewFeedback(self.user['userID'],int(a['id'])),
                             success='Feedback marked reviewed.')

    @requires_role('Owner', 'Employee')
    def feedback_details(self):
        a=self.ask('View feedback',[('id','Feedback ID',self.selected_id(),'text')],confirm='View')
        if a:
            records=self.run_action(lambda:self.feedback.view_feedback(self.user['userID'],int(a['id'])),refresh=False)
            if records is not None:self._records_dialog('Feedback details',[asdict(f) for f in records])

    @requires_role('Owner', 'Employee')
    def page_trends(self):
        self.trend_kind=getattr(self,'trend_kind','Sales')
        self.trend_buttons=self.section('Trend dashboard','Select a forecast and date range, then Generate.',[
            ('Sales forecast',lambda:self.select_forecast('Sales')),
            ('Revenue forecast',lambda:self.select_forecast('Financial')),
            ('Ingredient forecast',lambda:self.select_forecast('Inventory'))])
        panel=card(self.body,25)
        panel.pack(fill='x')
        tk.Label(panel,text='Predict sales, revenue and ingredient consumption',bg=SURFACE,fg=INK,
            font=(FONT,15,'bold'),anchor='center',justify='center').pack(fill='x')
        tk.Label(panel,text='Forecasts use the last three recorded dates, not a machine learning model.\n'
            'Results are planning estimates only. No inventory order is placed automatically.',
            bg=SURFACE,fg=MUTED,justify='center',font=(FONT,11)).pack(fill='x',pady=(10,15))
        for typ in ('Sales','Financial'):
            points=BusinessData(typ,self.db_path).retrieve_data()
            tk.Label(panel,text=f'{typ}: {len(points)} recorded dates',bg=SURFACE,fg=INK,
                     font=(FONT,11),anchor='center',justify='center').pack(fill='x',pady=3)
        self.trend_start=tk.StringVar(value=getattr(self,'_trend_start',''))
        self.trend_end=tk.StringVar(value=getattr(self,'_trend_end',''))
        for label,var in [('Start Date (YYYY-MM-DD, Optional)',self.trend_start),('End Date (YYYY-MM-DD, Optional)',self.trend_end)]:
            tk.Label(panel,text=label,bg=SURFACE,fg=INK).pack(fill='x',pady=(8,3))
            ttk.Entry(panel,textvariable=var,font='ShopDropdownFont',style='Search.TEntry',justify='center').pack(fill='x')
        ingredients=IngredientData.list_ingredients(self.db_path)
        self.trend_ingredient_choice=tk.StringVar(value=f"{ingredients[0]['ingredientID']}: {ingredients[0]['ingredientName']}" if ingredients else '')
        self.trend_ingredient_controls=tk.Frame(panel,bg=SURFACE)
        tk.Label(self.trend_ingredient_controls,text='Ingredient',bg=SURFACE,fg=INK).pack(fill='x',pady=(8,3))
        SmoothCombobox(self.trend_ingredient_controls,textvariable=self.trend_ingredient_choice,state='readonly',
            values=[f"{r['ingredientID']}: {title_label(r['ingredientName'])}" for r in ingredients]).pack(fill='x')
        self.trend_generate_button=action_button(panel,'Generate',self.generate_forecast)
        self.trend_generate_button.pack(fill='x',pady=(12,0))
        self.select_forecast(self.trend_kind,clear=False)

    def select_forecast(self,kind,clear=True):
        self.trend_kind=kind
        if kind=='Inventory':self.trend_ingredient_controls.pack(fill='x',before=self.trend_generate_button)
        else:self.trend_ingredient_controls.pack_forget()
        for value,button in zip(('Sales','Financial','Inventory'),self.trend_buttons):
            color=ACCENT if value==kind else SECONDARY
            button_colors(button,color,'white' if value==kind else INK)
        if clear and getattr(self,'trend_results',None) and self.trend_results.winfo_exists():
            self.trend_results.destroy();self.trend_results=None

    def generate_forecast(self):
        if self.trend_kind=='Inventory':
            raw=self.trend_ingredient_choice.get()
            if not raw:
                messagebox.showinfo('No inventory','Create an ingredient first.',parent=self);return
            self.trend_ingredient(int(raw.split(':')[0]))
        else:self.trend_show(self.trend_kind)

    def _trend_range(self):
        self._trend_start=self.trend_start.get().strip() if self.trend_start is not None else ''
        self._trend_end=self.trend_end.get().strip() if self.trend_end is not None else ''
        return self._trend_start,self._trend_end

    @requires_role('Owner', 'Employee')
    def trend_show(self,kind):
        def compute():
            source=BusinessData(kind,self.db_path)
            history=source.retrieve_data(*self._trend_range())
            if len(history)<TrendPrediction.MIN_OBSERVATIONS:
                messagebox.showinfo('More history needed',
                    'At least three distinct dates of completed-order history are required for this forecast.',parent=self)
                predictor=TrendPrediction(source);predictor.generate_prediction(history)
                self.display_graph(history,predictor,title='Recorded history',ylabel='Value')
                return
            prediction=TrendPrediction(source)
            estimate=prediction.generate_prediction(history)
            trend=prediction.generate_trend(history)
            self.display_graph(history,prediction,
                title='Net Order Revenue' if kind=='Financial' else 'Completed Orders',
                ylabel='Revenue (CAD)' if kind=='Financial' else 'Number of orders')
        self.run_action(compute,refresh=False)

    def display_graph(self,history,prediction,*,title,ylabel,summary=''):
        """Embed optional Matplotlib output and its source records in the page."""
        if not hasattr(self,'body'):self.show_page('Trends')
        if not getattr(self,'trend_results',None) or not self.trend_results.winfo_exists():
            self.trend_results=tk.Frame(self.body,bg=LIGHT)
            self.trend_results.pack(fill='both',expand=True)
        for child in self.trend_results.winfo_children():child.destroy()
        text=summary or (f'{title}: {prediction.predicted_value:,.2f} for {prediction.prediction_date} - {prediction.generate_trend(history)}' if prediction.predicted_value is not None else 'At least three distinct recorded dates are required for a forecast.')
        tk.Label(self.trend_results,text=text,bg=LIGHT,fg=INK,justify='center',wraplength=700).pack(fill='x',pady=10)
        opened=False
        table_rows=[{'date':r.get('lastRecordedAt') or r['date'],'value':r['value']} for r in history]
        for row in table_rows:
            if len(row['date'])==10:
                row['date']+=' (Time Not Recorded)'
        columns=[('date','Recorded date'),('value',ylabel)]
        if prediction.predicted_value is None:
            self.table(table_rows,columns,parent=self.trend_results)
            return False
        try:
            from matplotlib.figure import Figure
            from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
            figure=Figure(figsize=(9,4),dpi=100,layout='constrained')
            axis=figure.add_subplot(111)
            import matplotlib.dates as mdates
            def chart_time(raw):
                parsed=datetime.fromisoformat(raw)
                return parsed.replace(tzinfo=EST) if parsed.tzinfo is None else parsed.astimezone(EST)
            days=[chart_time(r.get('lastRecordedAt') or r['date']) for r in history]
            values=[r['value'] for r in history]
            axis.plot(days,values,marker='o',label='Recorded history')
            axis.plot([days[-1],chart_time(prediction.prediction_date)],
                [values[-1],prediction.predicted_value],marker='D',linestyle='--',label='Next-day estimate')
            axis.set(title=title,ylabel=ylabel,xlabel='Activity Date / Time (EST) | Daily Totals');axis.legend();axis.grid(alpha=.25)
            ticks=days[::max(1,(len(days)+5)//6)]
            if days[-1] not in ticks:ticks.append(days[-1])
            axis.set_xticks(ticks)
            axis.xaxis.set_major_formatter(mdates.DateFormatter('%m-%d\n%H:%M',tz=EST))
            figure.set_facecolor(SURFACE);axis.set_facecolor(SURFACE)
            axis.tick_params(colors=INK);axis.xaxis.label.set_color(INK);axis.yaxis.label.set_color(INK);axis.title.set_color(INK)
            axis.tick_params(axis='x',labelrotation=30)
            canvas=FigureCanvasTkAgg(figure,master=self.trend_results)
            toolbar=NavigationToolbar2Tk(canvas,self.trend_results,pack_toolbar=False)
            toolbar._round_radius=6
            canvas.get_tk_widget()._round_radius=8
            canvas.get_tk_widget().configure(bg=SURFACE)
            toolbar.update();toolbar.pack(fill='x')
            canvas.draw();canvas.get_tk_widget().pack(fill='both',expand=True)
            self.trend_figure=figure
            opened=True
        except (ImportError,OSError,RuntimeError,ValueError,tk.TclError) as exc:
            tk.Label(self.trend_results,text=f'Graph unavailable: {exc}. Numerical forecast and history remain available.',
                bg=LIGHT,fg=MUTED,wraplength=650).pack(fill='x')
        self.table(table_rows,columns,parent=self.trend_results)
        return opened

    @requires_role('Owner', 'Employee')
    def trend_ingredient(self, ingredient_id=None):
        items=IngredientData.list_ingredients(self.db_path)
        if not items:
            messagebox.showinfo('No inventory','Create some ingredients before forecasting.',parent=self)
            return
        if ingredient_id is None:
            choices=[f"{v['ingredientID']}: {v['ingredientName']}" for v in items]
            a=self.ask('Select ingredient',[('ingredient','Ingredient',choices[0],'choice',choices)])
            if not a:return
            ingredient_id=int(a['ingredient'].split(':')[0])
        def compute():
            item=next(v for v in items if v['ingredientID']==ingredient_id)
            unit=item['unit'] or 'unit'
            source=IngredientData(ingredient_id,self.db_path)
            history=source.retrieve_data(*self._trend_range())
            if len(history)<TrendPrediction.MIN_OBSERVATIONS:
                messagebox.showinfo('More consumption history needed',
                    'At least three distinct dates of completed-order ingredient consumption are required.',parent=self)
                predictor=TrendPrediction(source);predictor.generate_prediction(history)
                self.display_graph(history,predictor,title='Recorded history',ylabel='Value')
                return
            predictor=TrendPrediction(source)
            result=predictor.generate_prediction(history)
            trend=predictor.generate_trend(history)
            stock=float(item['quantityOnHand'] or 0)
            reorder=float(item['reorderLevel'] or 0)
            rate,days=ingredient_calendar_rate(history)
            week=rate*7
            coverage=f'{stock/rate:.1f} days at recorded pace' if rate>0 else 'Unavailable for a zero-use forecast'
            recommendation=('Consider replenishment: estimated use exceeds current stock.' if stock<week else
                'Current stock is at or below its reorder level.' if stock<=reorder else
                'Stock appears sufficient for seven days at this estimated rate.')
            summary=(f"{item['ingredientName']}\nCurrent stock: {stock:,.2f} {unit}\nReorder level: {reorder:,.2f} {unit}\n"
                f"Average per recorded date: {mean(v['value'] for v in history):,.2f} {unit}\n"
                f'Next recorded-day estimate (last three): {result:,.2f} {unit}\n'
                f'Recorded use averaged over {days} calendar days: {rate:,.2f} {unit}/day\n'
                f'7-day estimate at recorded pace: {week:,.2f} {unit}\n'
                f'Stock coverage: {coverage}\nTrend: {trend}\n{recommendation}\n'
                f"Rate sample: {history[-3]['date']} to {history[-1]['date']}. Current demand may differ.")
            self.display_graph(history,predictor,title=f"{item['ingredientName']} Consumption",ylabel=f'{unit} consumed',summary=summary)
        self.run_action(compute,refresh=False)

def main():
    app=OnigiriDesktop()
    app.mainloop()


if __name__=='__main__':
    main()
