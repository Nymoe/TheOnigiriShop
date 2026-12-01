"""Reusable desktop presentation helpers."""
from datetime import datetime, timezone, timedelta
from tkinter import ttk
from tkinter import font as tkfont
import tkinter as tk
from time import perf_counter
from desktop_icons import eye_icon, rgba_photo, checkbox_icon, notebook_tab_icon


FADE_STEPS=12
FADE_SECONDS=.12
DROPDOWN_FONT=('Segoe UI',12)


def modern_checkbuttons(window,palette,scale=1):
    size=round(22*scale)
    key=(size,palette['ENTRY'],palette['BORDER'],palette['ACCENT'])
    if getattr(window,'_active_check_style',None)==key:return
    window._active_check_style=key
    cache=getattr(window,'_check_images',{});window._check_images=cache
    style=ttk.Style(window)
    if key not in cache:
        off=checkbox_icon(window,palette['ENTRY'],palette['MUTED'],palette['INK'],False,size)
        on=checkbox_icon(window,palette['ACCENT'],palette['ACCENT'],'white',True,size)
        element=f'Shop.Check{len(cache)}.indicator'
        style.element_create(element,'image',off,('selected',on),sticky='w')
        cache[key]=(element,off,on)
    element=cache[key][0]
    style.layout('Shop.TCheckbutton',[('Checkbutton.padding',{'sticky':'nswe','children':[
        (element,{'side':'left','sticky':'w'}),('Checkbutton.focus',{'side':'left','sticky':'w',
        'children':[('Checkbutton.label',{'sticky':'w'})]})]})])
    style.configure('Shop.TCheckbutton',font=('Segoe UI',round(12*scale)),padding=(0,4),
                    background=palette['SURFACE'],foreground=palette['INK'],focuscolor=palette['ACCENT'])
    style.map('Shop.TCheckbutton',background=[('active',palette['SURFACE'])],
              foreground=[('disabled',palette['MUTED']),('!disabled',palette['INK'])])


def modern_notebooks(window,palette):
    style=ttk.Style(window)
    cache=getattr(window,'_tab_images',{});window._tab_images=cache
    key=tuple(palette[k] for k in ('SURFACE','HEADING','BORDER','LIGHT'))
    if key not in cache:
        off=notebook_tab_icon(window,palette['HEADING'],palette['BORDER'])
        on=notebook_tab_icon(window,palette['SURFACE'],palette['BORDER'])
        name=f'Shop.Tab{len(cache)}.tab'
        style.element_create(name,'image',off,('selected',on),border=(7,7,7,0),sticky='nswe')
        cache[key]=(name,off,on)
    style.configure('TNotebook',background=palette['LIGHT'],borderwidth=0,tabmargins=(0,0,0,0),
                    bordercolor=palette['LIGHT'],lightcolor=palette['LIGHT'],darkcolor=palette['LIGHT'])
    style.layout('TNotebook.Tab',[(cache[key][0],{'sticky':'nswe','children':[
        ('Notebook.padding',{'sticky':'nswe','children':[('Notebook.focus',{'sticky':'nswe',
        'children':[('Notebook.label',{'sticky':'nswe'})]})]})]})])
    style.configure('TNotebook.Tab',padding=(12,6),foreground=palette['INK'],background=palette['HEADING'])
    style.map('TNotebook.Tab',foreground=[('!disabled',palette['INK'])],background=[('selected',palette['SURFACE'])],
              padding=[('!disabled',(12,6))],expand=[('!disabled',(0,0,0,0))])


class SidebarNavigation(tk.Canvas):
    """Draw rows and the moving selection in one fixed paint surface."""

    def __init__(self,parent,pages,select,*,palette,text_size,announce):
        super().__init__(parent,bg=palette['DARK'],highlightthickness=0,bd=0,
                         takefocus=True,cursor='hand2')
        self.pages=tuple(pages)
        self._select=select
        self._announce=announce
        self._palette=palette
        self._normal=tkfont.Font(root=self,family='Segoe UI',size=10)
        self._bold=tkfont.Font(root=self,family='Segoe UI',size=10,weight='bold')
        self._width=1
        self._top=None
        self._target=None
        self._hover=None
        self._pointer_y=None
        self._bold_row=None
        self._keyboard_row=None
        self._hover_shape=self.create_polygon(0,0,0,0,0,0,fill=darken_color(palette['DARK']),
                                              smooth=True,state='hidden')
        self._selection=self.create_polygon(0,0,0,0,0,0,fill=palette['ACCENT'],
                                            smooth=True,state='hidden')
        self._stripe=self.create_polygon(0,0,0,0,0,0,fill=palette['SIDE_ACCENT'],smooth=True,state='hidden')
        self.labels={page:self.create_text(17,0,text=title_label(page),anchor='w',
                    font=self._normal,fill=palette['SIDE_TEXT']) for page in pages}
        self._focus_mark=self.create_rectangle(0,0,0,0,outline=palette['SIDE_TEXT'],
                                               dash=(2,2),state='hidden')
        self.set_text_size(text_size)
        self.bind('<Configure>',self._resize)
        self.bind('<Motion>',self._motion)
        self.bind('<Enter>',self._motion)
        self.bind('<Leave>',lambda _e:self._set_pointer(None))
        self.bind('<Button-1>',self._click)
        self.bind('<FocusIn>',self._focus_in)
        self.bind('<FocusOut>',lambda _e:self.itemconfigure(self._focus_mark,state='hidden'))
        for key,step in (('Up',-1),('Down',1),('Tab',1),('Shift-Tab',-1),('ISO_Left_Tab',-1)):
            self.bind(f'<{key}>',lambda e,d=step:self._step_focus(d,tab='Tab' in e.keysym))
        for key in ('Return','space'):
            self.bind(f'<{key}>',self._activate_focus)
        for sequence in ('<MouseWheel>','<Button-4>','<Button-5>'):
            self.bind(sequence,self._scroll)

    def _resize(self,event):
        if self._width!=event.width:
            self._width=event.width
            self._layout()

    def set_text_size(self,size):
        height=round(34*size/100)
        size=round(10*size/100)
        if getattr(self,'row_height',None)==height:
            return
        self._normal.configure(size=size)
        self._bold.configure(size=size)
        self.row_height=height
        if self._target in self.labels:
            self._top=self.row_top(self._target)
        self._layout()

    def row_top(self,page):
        return self.pages.index(page)*self.row_height

    def _layout(self):
        for i,page in enumerate(self.pages):
            self.coords(self.labels[page],17,(i+.5)*self.row_height)
        self.configure(scrollregion=(0,0,self._width,len(self.pages)*self.row_height))
        self._paint_hover()
        self.highlight(self._top)
        self._paint_focus()

    def _shape(self,item,top):
        width,height=self._width,self.row_height
        bottom=top+height
        r=min(6,width/2,height/2)
        self.coords(item,r,top,width-r,top,width,top,width,top+r,
                    width,bottom-r,width,bottom,width-r,bottom,r,bottom,
                    0,bottom,0,bottom-r,0,top+r,0,top)
        self.itemconfigure(item,state='normal')

    @property
    def highlight_top(self):
        return self._top

    def highlight(self,top):
        self._top=top
        bold=None
        if top is None:
            for item in (self._selection,self._stripe):self.itemconfigure(item,state='hidden')
        else:
            self._shape(self._selection,top)
            bottom=top+self.row_height
            radius=min(6,self._width/2,self.row_height/2)
            edge=min(7,self._width-radius)
            self.coords(self._stripe,radius,top,edge,top,edge,top,edge,bottom,edge,bottom,
                        radius,bottom,0,bottom,0,bottom-radius,0,top+radius,0,top)
            self.itemconfigure(self._stripe,state='normal')
            bold=self._page_at(top+self.row_height/2)
        if self._bold_row!=bold:
            if self._bold_row:
                self.itemconfigure(self.labels[self._bold_row],font=self._normal,fill=self._palette['SIDE_TEXT'])
            if bold:
                self.itemconfigure(self.labels[bold],font=self._bold,fill='white')
            self._bold_row=bold

    def set_target(self,page):
        self._target=page if page in self.labels else None

    def reveal(self,page):
        if page not in self.labels:return
        top=self.canvasy(0)
        y=self.row_top(page)
        end=y+self.row_height
        height=self.winfo_height()
        total=max(1,len(self.pages)*self.row_height)
        if y<top:self.yview_moveto(y/total)
        elif end>top+height:self.yview_moveto(max(0,end-height)/total)
        self._set_pointer(self._pointer_y)

    def _page_at(self,y):
        index=int(y//self.row_height)
        return self.pages[index] if 0<=index<len(self.pages) else None

    def _motion(self,event):
        self._set_pointer(event.y)

    def _set_pointer(self,y):
        self._pointer_y=y
        row=self._page_at(self.canvasy(y)) if y is not None else None
        if self._hover!=row:
            self._hover=row
            self._paint_hover()

    def _paint_hover(self):
        if self._hover is None:
            self.itemconfigure(self._hover_shape,state='hidden')
        else:
            self._shape(self._hover_shape,self.row_top(self._hover))

    def _scroll(self,event):
        direction=-1 if (event.delta>0 or getattr(event,'num',0)==4) else 1
        result=scroll_if_needed(self,direction)
        self._set_pointer(event.y)
        return result

    def _click(self,event):
        page=self._page_at(self.canvasy(event.y))
        if page:self._select(page)
        return 'break'

    def _focus_in(self,_event):
        self._keyboard_row=self._target or self.pages[0]
        self.accessible_name=title_label(self._keyboard_row)
        self.reveal(self._keyboard_row)
        self._paint_focus()

    def _paint_focus(self):
        if self._keyboard_row and str(self.tk.call('focus'))==str(self):
            y=self.row_top(self._keyboard_row)
            self.coords(self._focus_mark,2,y+2,max(2,self._width-2),y+self.row_height-2)
            self.itemconfigure(self._focus_mark,state='normal')

    def _step_focus(self,step,*,tab):
        index=self.pages.index(self._keyboard_row or self.pages[0])+step
        if not 0<=index<len(self.pages):return None if tab else 'break'
        self._keyboard_row=self.pages[index]
        self.accessible_name=title_label(self._keyboard_row)
        self.reveal(self._keyboard_row)
        self._paint_focus()
        self._announce(self)
        return 'break'

    def _activate_focus(self,_event):
        if self._keyboard_row:self._select(self._keyboard_row)
        return 'break'


class RoundedFrame(tk.Frame):
    """A normal layout frame with a rounded, theme-coloured surface behind it."""
    def __init__(self,parent,*,radius=8,**kwargs):
        border=kwargs.pop('highlightbackground',None)
        thickness=kwargs.pop('highlightthickness',0)
        super().__init__(parent,highlightthickness=0,**kwargs)
        self._round_radius=radius
        self._surface_border=border if thickness else None
        self._surface_canvas=tk.Canvas(self,bd=0,highlightthickness=0,takefocus=False)
        self._surface_canvas._decoration=True
        self._surface_canvas.place(x=0,y=0,relwidth=1,relheight=1,bordermode='ignore')
        self.tk.call('lower',self._surface_canvas._w)
        # Application layouts may replace the frame's Configure binding.
        # The private drawing layer must repaint independently of those handlers.
        self._surface_canvas.bind('<Configure>',self._draw_surface,add='+')

    def _draw_surface(self,_event=None):
        width,height=self.winfo_width(),self.winfo_height()
        if width<2 or height<2:return
        fill=self.cget('bg')
        try:outside=self.master.cget('bg')
        except tk.TclError:outside=fill
        canvas=self._surface_canvas
        canvas.configure(bg=outside)
        radius=min(self._round_radius,width/2,height/2)
        points=[radius,.5,width-radius,.5,width-.5,.5,width-.5,radius,
                width-.5,height-radius,width-.5,height-.5,width-radius,height-.5,
                radius,height-.5,.5,height-.5,.5,height-radius,.5,radius,.5,.5]
        canvas.delete('surface')
        canvas.create_polygon(points,smooth=True,splinesteps=24,fill=fill,
                              outline='',tags='surface')
        rounding=getattr(self._root(),'_rounding',None)
        if rounding:rounding.apply(self)


class RoundedControls:
    """Small antialiased corner patches around existing native controls.

    Only the corners are rasterized. Wide fields keep their native centre and
    borders, avoiding stretched/tiled images and retaining native input bindings.
    """
    def __init__(self,window):
        from collections import OrderedDict
        self.window=window
        self._geometry={};self._proxies={};self._photos=OrderedDict();self._coverage={};self._paint_after={}
        self._button_clip=None
        if window.tk.call('tk','windowingsystem')=='win32':
            import ctypes as c
            from ctypes import wintypes as w
            user=c.WinDLL('user32')
            user.GetWindowLongW.argtypes=[w.HWND,c.c_int];user.GetWindowLongW.restype=w.LONG
            user.SetWindowLongW.argtypes=[w.HWND,c.c_int,w.LONG]
            self._button_clip=user
        for sequence in ('<Map>','<Configure>','<Expose>','<FocusIn>','<FocusOut>','<Enter>','<Leave>',
                         '<ButtonPress-1>','<ButtonRelease-1>','<KeyPress-space>','<KeyRelease-space>',
                         '<KeyRelease-Return>','<<ThemeChanged>>','<<NotebookTabChanged>>','<<TreeviewSelect>>'):
            window.bind_all(sequence,self._event,add='+')
        window.bind_all('<Unmap>',self._unmap,add='+')
        window.bind_all('<Destroy>',self._forget,add='+')

    def _forget(self,event):
        path=str(event.widget)
        pending=self._paint_after.pop(path,None)
        if pending is not None:self.window.after_cancel(pending)
        self._geometry.pop(path,None);self._proxies.pop(path,None)

    def _event(self,event):
        widget=event.widget
        if getattr(widget,'_decoration',False):return
        if getattr(widget,'_sidebar_hover_group',None) is not None and event.type in (
            tk.EventType.Enter, tk.EventType.Leave,
        ):return  # The sidebar's hover handler paints the whole button once.
        path=str(widget)
        if getattr(widget,'_dropdown_picker',False):
            if event.type in (tk.EventType.Map,tk.EventType.Configure):
                widget._queue_row_paint()
            return
        if event.type==tk.EventType.Expose and path in self._geometry:
            return  # Existing layers redraw themselves on exposure.
        popup=path if path.endswith('.popdown') else path+'.popdown' if isinstance(widget,ttk.Combobox) else None
        if popup and self.window.tk.call('winfo','exists',popup) and self.window.tk.call('winfo','ismapped',popup):
            combo=popup.removesuffix('.popdown')
            above=int(self.window.tk.call('winfo','rooty',popup))<int(self.window.tk.call('winfo','rooty',combo))
            self.join_dropdown(combo,popup,above);return
        if isinstance(widget,(tk.Button,tk.Entry,tk.Spinbox,tk.Text,tk.Listbox,ttk.Entry,ttk.Combobox,ttk.Treeview,ttk.Notebook)) or getattr(widget,'_round_radius',None):
            # Windows owner-drawn buttons can cover unchanged corner layers
            # during a native press or release. Ordinary exposes need no raise.
            force=isinstance(widget,tk.Button) and event.type in (
                tk.EventType.ButtonPress,tk.EventType.ButtonRelease,tk.EventType.KeyPress,tk.EventType.KeyRelease)
            self.apply(widget,force_repaint=force)

    def _unmap(self,event):
        path=str(event.widget)
        if path.endswith('.popdown'):
            combo=path.removesuffix('.popdown')
            if self.window.tk.call('winfo','exists',combo):self.apply(combo)

    def _widget(self,path):
        try:return self.window.nametowidget(path)
        except KeyError:
            if path.endswith('.popdown'):
                parent=self.window.nametowidget(path.removesuffix('.popdown'))
                name='popdown'
            elif path.endswith('.popdown.f'):
                parent=self._widget(path.removesuffix('.f'))
                name='f'
            else:return None
            # The native Tcl popup and its frame own the picker and masks.
            # Register wrappers so those children follow normal destruction.
            proxy=tk.Frame.__new__(tk.Frame)
            proxy.master=parent;proxy.tk=parent.tk;proxy._w=path
            proxy._name=name;proxy.children={};proxy._tclCommands=[]
            if name=='popdown':proxy._round_radius=6
            parent.children[name]=proxy;self._proxies[path]=proxy
            return proxy

    def _background(self,widget):
        override=getattr(widget,'_round_outside',None)
        if override:return override
        if str(widget).endswith('.popdown'):return self._background(widget.master)
        try:return widget.master.cget('bg')
        except tk.TclError:
            parent=widget.master
            if isinstance(parent,ttk.Widget):
                name=parent.cget('style') or parent.winfo_class()
                return ttk.Style(parent).lookup(name,'background',parent.state()) or self.window._dropdown_palette['SURFACE']
            return self.window._dropdown_palette['SURFACE']

    def _queue_paint(self,widget):
        path=str(widget)
        if path in self._paint_after:return
        def paint():
            self._paint_after.pop(path,None)
            if not widget.winfo_exists():return
            # Native button/entry drawing runs at idle too. Repaint the small
            # corner windows afterwards so presses cannot paint over them.
            for layer in [*getattr(widget,'_aa_corners',{}).values(),*getattr(widget,'_aa_edges',{}).values()]:
                if layer.winfo_manager():
                    self.window.tk.call('raise',str(layer))
                    layer.event_generate('<Expose>')
        self._paint_after[path]=self.window.after_idle(paint)

    def _appearance(self,widget):
        palette=self.window._dropdown_palette
        if str(widget).endswith('.popdown'):
            return palette['ENTRY'],palette['ACCENT'],2,None
        if isinstance(widget,ttk.Widget):
            style=ttk.Style(widget);name=widget.cget('style') or widget.winfo_class();state=widget.state()
            fill=style.lookup(name,'fieldbackground',state) or style.lookup(name,'background',state) or palette['SURFACE']
            if isinstance(widget,(ttk.Entry,ttk.Combobox)):
                if getattr(widget,'_tab_focus',False):return fill,palette['ACCENT'],2,None
                return fill,style.lookup(name,'bordercolor',state) or palette['BORDER'],2,None
            top=style.lookup(name+'.Heading','background') if isinstance(widget,ttk.Treeview) and 'headings' in str(widget.cget('show')) else None
            if isinstance(widget,ttk.Treeview):
                return fill,palette['ACCENT'] if widget.instate(['focus']) else palette['BORDER'],1,top
            return fill,None,0,top
        fill=widget.cget('bg')
        if isinstance(widget,tk.Button) and widget.cget('state')=='active':fill=widget.cget('activebackground')
        if isinstance(widget,tk.Button) and str(self.window.tk.call('focus'))==str(widget):
            return fill,palette['INK'] if fill==palette['ACCENT'] else palette['ACCENT'],2,None
        if isinstance(widget,RoundedFrame):
            return fill,widget._surface_border,1 if widget._surface_border else 0,None
        # The combobox picker is created in Tcl and need not have a Python
        # widget wrapper. Compare paths rather than resolving its focus object.
        border=palette['ACCENT'] if str(self.window.tk.call('focus'))==str(widget) else palette['BORDER']
        if isinstance(widget,(tk.Text,tk.Listbox)):
            stroke=widget.winfo_pixels(widget.cget('highlightthickness'))+widget.winfo_pixels(widget.cget('bd'))
            return fill,border if stroke else None,stroke,None
        return fill,border if isinstance(widget,(tk.Entry,tk.Spinbox)) else None,2 if isinstance(widget,(tk.Entry,tk.Spinbox)) else 0,None

    def _corner_coverage(self,radius,stroke,square):
        geometry=(radius,stroke,square)
        if geometry not in self._coverage:
            coverage=[]
            for y in range(radius):
                for x in range(radius):
                    inner=outline=0
                    for sy in range(4):
                        for sx in range(4):
                            px=x+(sx+.5)/4;py=y+(sy+.5)/4
                            distance=((radius-px)**2+(radius-py)**2)**.5
                            outer=square or distance<=radius
                            inside=outer and (px>=stroke and py>=stroke if square else distance<=radius-stroke)
                            inner+=inside;outline+=bool(outer and not inside)
                    coverage.append((inner/16,outline/16))
            self._coverage[geometry]=coverage
        return self._coverage[geometry]

    def _corner(self,radius,stroke,fill,border,outside,corner,square,seam,selection=None):
        key=(radius,stroke,fill,border,outside,corner,square,seam,selection)
        if key in self._photos:
            self._photos.move_to_end(key);return self._photos[key]
        coverage=self._corner_coverage(radius,stroke,square)
        rgb=lambda color:tuple(v/257 for v in self.window.winfo_rgb(color))
        f=rgb(fill);b=rgb(border or fill);o=rgb(outside);pixels=[]
        selected_fill=rgb(selection[4]) if selection else None
        for y in range(radius):
            for x in range(radius):
                xx=radius-1-x if corner.endswith('e') else x
                yy=radius-1-y if corner.startswith('s') else y
                inside,outline=coverage[yy*radius+xx]
                if seam and yy==0 and xx>=stroke:inside,outline=1,0
                visible_fill=f
                if selection:
                    left,top,right,bottom,_,row_radius=selection
                    if left<=x<right and top<=y<bottom:
                        row_x=min(x-left,right-x-1);row_y=y-top
                        alpha=1
                        if row_x<row_radius and row_y<row_radius:
                            alpha=self._corner_coverage(row_radius,0,False)[row_y*row_radius+row_x][0]
                        visible_fill=tuple(base+(active-base)*alpha for base,active in zip(f,selected_fill))
                pixels.extend((*[round(visible_fill[i]*inside+b[i]*outline+o[i]*(1-inside-outline))
                                 for i in range(3)],255))
        image=rgba_photo(self.window,radius,radius,pixels)
        self._photos[key]=image
        if len(self._photos)>384:self._photos.popitem(last=False)
        return image

    def _wire(self,layer,widget):
        layer._decoration=True
        def forward(event,sequence):
            target=getattr(widget,'_round_hit_target',widget)
            if not target.winfo_exists():return
            x=event.x_root-target.winfo_rootx();y=event.y_root-target.winfo_rooty()
            if sequence=='<Leave>' and 0<=x<target.winfo_width() and 0<=y<target.winfo_height():
                return 'break'
            options={'x':x,'y':y}
            if sequence=='<MouseWheel>':options['delta']=event.delta
            target.event_generate(sequence,**options)
            return 'break'
        sequences = ('<Enter>','<Leave>','<ButtonPress-1>','<ButtonRelease-1>','<MouseWheel>')
        if getattr(widget,'_sidebar_hover_group',None) is None:
            sequences += ('<Motion>',)
        for sequence in sequences:
            layer.bind(sequence,lambda event,s=sequence:forward(event,s))

    def clear_tree_row_corners(self,tree,*,hover_only=False):
        for (slot,_corner),layer in getattr(tree,'_aa_rows',{}).items():
            if (not hover_only or slot=='hover') and layer.winfo_manager():
                layer.place_forget()

    def _clip_children(self,widget):
        if self._button_clip:
            handle=widget.winfo_id()
            if getattr(widget,'_clip_handle',None)!=handle:
                style=self._button_clip.GetWindowLongW(handle,-16)
                self._button_clip.SetWindowLongW(handle,-16,style|0x02000000)  # WS_CLIPCHILDREN
                widget._clip_handle=handle

    def refresh_tree_rows(self,tree):
        picker=getattr(tree,'_dropdown_picker',False)
        edge_selection=getattr(tree,'_selection_meets_border',False)
        inset=0 if picker else 1
        self._clip_children(tree)
        masks=getattr(tree,'_aa_rows',{});tree._aa_rows=masks
        selected=tree.selection()
        hover=getattr(tree,'_hover_row','')
        rows=list(enumerate(selected))
        if hover and hover not in selected:
            rows.append(('hover',hover))
        used=set();palette=self.window._dropdown_palette
        outside=palette['ENTRY' if picker else 'SURFACE']
        for index,row in rows:
            if not tree.exists(row):continue
            box=tree.bbox(row)
            if not box:continue
            x,y,width,height=box
            left=max(inset,x);right=min(tree.winfo_width()-inset,x+width)
            bottom=min(tree.winfo_height()-inset,y+height)
            radius=min(6,(bottom-y)//2,(right-left)//2)
            if radius<2 or y<inset:continue
            fill=palette['SELECTED'] if row in selected else tree.tag_configure('hover','background')
            if not fill:continue
            fill=str(fill)
            for corner,px,py,anchor in (('nw',left,y,'nw'),('ne',right,y,'ne'),('sw',left,bottom,'sw'),('se',right,bottom,'se')):
                key=(index,corner);used.add(key);layer=masks.get(key)
                if layer is None:
                    layer=tk.Canvas(tree,bd=0,highlightthickness=0,takefocus=False)
                    self._wire(layer,tree);masks[key]=layer
                    layer._corner_item=layer.create_image(0,0,anchor='nw')
                # The popup border supplies the outside curve along the last row.
                square=picker and corner.startswith('s') and y+height>=tree.winfo_height()
                if edge_selection and row in selected:
                    square=(y<=inset if corner.startswith('n') else bottom>=tree.winfo_height()-inset)
                signature=(px,py,anchor,fill,outside,radius,square)
                if getattr(layer,'_row_geometry',None)!=signature:
                    if layer.winfo_manager():
                        layer.place_forget()
                    layer._row_geometry=signature
                    photo=self._corner(radius,0,fill,None,outside,corner,square,False)
                    layer._corner_photo=photo;layer.itemconfigure(layer._corner_item,image=photo)
                if not layer.winfo_manager():
                    layer.place(x=px,y=py,width=radius,height=radius,anchor=anchor,bordermode='ignore')
        for key,layer in masks.items():
            if key not in used and layer.winfo_manager():
                layer.place_forget()

        if picker:self._fill_selection_corners(tree,tree.master.master)
        elif edge_selection:self._fill_selection_corners(tree,tree)

    def _fill_selection_corners(self,tree,popup):
        geometry=self._geometry.get(str(popup))
        if geometry is None or not tree.winfo_ismapped():return
        _,width,height,radius,join,fill,border,outside,stroke,_=geometry
        selected=tree.selection()
        box=tree.bbox(selected[0]) if selected else ()
        if box:
            x,y,w,h=box
            left=tree.winfo_rootx()-popup.winfo_rootx()+x
            top=tree.winfo_rooty()-popup.winfo_rooty()
            bounds=(left,top+max(0,y),left+w,top+min(tree.winfo_height(),y+h))
        for corner,layer in popup._aa_corners.items():
            x=width-radius if corner.endswith('e') else 0
            y=height-radius if corner.startswith('s') else 0
            selection=None
            if box and bounds[0]<x+radius and x<bounds[2] and bounds[1]<y+radius and y<bounds[3]:
                selection=(bounds[0]-x,bounds[1]-y,bounds[2]-x,bounds[3]-y,
                           self.window._dropdown_palette['SELECTED'],0 if popup is tree else min(6,h//2,w//2))
            square=(join=='top' and corner.startswith('n')) or (join=='bottom' and corner.startswith('s'))
            photo=self._corner(radius,stroke,fill,border,outside,corner,square,square,selection)
            if layer._corner_photo is not photo:
                layer._corner_photo=photo
                layer.itemconfigure(layer._corner_item,image=photo)
            if popup is tree:self.window.tk.call('raise',str(layer))

    def apply(self,widget,join=None,*,repaint=True,force_repaint=False):
        path=str(widget);app=self.window.tk
        if not app.call('winfo','exists',path):return
        if not isinstance(widget,tk.Widget):widget=self._widget(path)
        if widget is None:return
        if isinstance(widget,tk.Button):
            self._clip_children(widget)
        if join is None and isinstance(widget,ttk.Combobox):
            popup=path+'.popdown'
            if app.call('winfo','exists',popup) and app.call('winfo','ismapped',popup):
                join='top' if int(app.call('winfo','rooty',popup))<widget.winfo_rooty() else 'bottom'
        width,height=widget.winfo_width(),widget.winfo_height()
        if width<3 or height<3:return
        radius=min(getattr(widget,'_round_radius',6),width//2,height//2)
        fill,border,stroke,top=self._appearance(widget);outside=self._background(widget)
        if isinstance(widget,ttk.Treeview):self.refresh_tree_rows(widget)
        geometry=(widget.winfo_id(),width,height,radius,join,fill,border,outside,stroke,top)
        changed=self._geometry.get(path)!=geometry
        if repaint and (changed or force_repaint):self._queue_paint(widget)
        if not changed:return
        self._geometry[path]=geometry
        stable = getattr(widget,'_sidebar_hover_group',None) is not None
        masks=getattr(widget,'_aa_corners',{});widget._aa_corners=masks
        for corner,rx,ry,anchor in (('nw',0,0,'nw'),('ne',1,0,'ne'),('sw',0,1,'sw'),('se',1,1,'se')):
            if isinstance(widget,ttk.Notebook) and corner.startswith('n'):
                if corner in masks:masks[corner].place_forget()
                continue  # The native notebook's individual tabs own these corners.
            square=(join=='top' and corner.startswith('n')) or (join=='bottom' and corner.startswith('s'))
            local_fill=top if top and corner.startswith('n') else fill
            if not stable and not border and local_fill==outside:
                if corner in masks:masks[corner].place_forget()
                continue
            layer=masks.get(corner)
            if layer is None:
                layer=tk.Canvas(widget,bd=0,highlightthickness=0,takefocus=False)
                self._wire(layer,widget);masks[corner]=layer
                layer._corner_item=layer.create_image(0,0,anchor='nw')
            image=self._corner(radius,stroke,local_fill,border,outside,corner,square,square and path.endswith('.popdown'))
            layer._corner_photo=image
            layer.itemconfigure(layer._corner_item,image=image)
            placement = (radius, outside)
            if not stable or getattr(layer,'_button_placement',None)!=placement:
                layer.configure(bg=outside,width=radius,height=radius)
                layer.place(relx=rx,rely=ry,anchor=anchor,width=radius,height=radius,bordermode='ignore')
                app.call('raise',str(layer))
                layer._button_placement=placement
            if stable:
                # Warm up both states before the pointer arrives.
                base=getattr(widget,'_normal_bg',fill)
                self._corner(radius,stroke,darken_color(base),border,outside,corner,square,False)
        if isinstance(widget,tk.Button) and not border:
            for edge in getattr(widget,'_aa_edges',{}).values():edge.place_forget()
        if (isinstance(widget,tk.Button) and border) or isinstance(widget,(ttk.Entry,ttk.Combobox,ttk.Treeview,tk.Entry,tk.Spinbox)) or path.endswith('.popdown') or isinstance(widget,(RoundedFrame,tk.Text,tk.Listbox)) and border:
            edges=getattr(widget,'_aa_edges',{});widget._aa_edges=edges
            for side in ('top','bottom','left','right'):
                layer=edges.get(side)
                if layer is None:
                    layer=tk.Frame(widget,bd=0,highlightthickness=0,takefocus=False)
                    self._wire(layer,widget);edges[side]=layer
                if path.endswith('.popdown') and side==join:
                    layer.place_forget();continue
                layer.configure(bg=border)
                if side in ('top','bottom'):
                    layer.place(x=radius,y=0 if side=='top' else height-stroke,relwidth=1,width=-2*radius,height=stroke,bordermode='ignore')
                else:
                    layer.place(x=0 if side=='left' else width-stroke,y=radius,width=stroke,relheight=1,height=-2*radius,bordermode='ignore')
                app.call('raise',str(layer))

        if getattr(widget,'_selection_meets_border',False):
            self._fill_selection_corners(widget,widget)

    def join_dropdown(self,combo,popup,above):
        self.apply(combo,join='top' if above else 'bottom')
        self.apply(popup,join='bottom' if above else 'top')
        frame=self._widget(popup+'.f')
        tree=frame.children.get('picker')
        if tree is not None:self._fill_selection_corners(tree,tree.master.master)


def show_dropdown_popup(window,event):
    popup=str(event.widget)
    app=window.tk
    picker=popup+'.f.picker'
    staged=(app.call('winfo','exists',picker) and app.call('tk','windowingsystem')=='win32')
    try:
        join_dropdown_popup(window,popup)
        if staged:
            # Settle the new viewport before painting its selected row. Keep
            # the window transparent until the small corner layers are mapped.
            app.call('update','idletasks')
            if app.call('winfo','ismapped',popup):
                tree=window.nametowidget(picker)
                window._rounding.refresh_tree_rows(tree)
                app.call('update','idletasks')
    finally:
        if staged and app.call('winfo','exists',popup):
            app.call('wm','attributes',popup,'-alpha',1)


def join_dropdown_popup(window,popup):
    """Align the native list with its field and draw one shared divider.

    Keep Tk's popup ownership, scrolling widgets and grab handling intact.
    The native two-pixel outlines share their joining edge in either direction.
    """
    tkapp=window.tk
    if not tkapp.call('winfo','exists',popup):return
    combo=tkapp.call('winfo','parent',popup)
    tree=popup+'.f.picker'
    if tkapp.call('winfo','exists',tree):
        tkapp.call('grid','remove',popup+'.f.l')
        tkapp.call('grid',tree,'-row',0,'-column',0,'-sticky','nsew','-padx',2,'-pady',2)
        tkapp.call('update','idletasks')
        tkapp.call('after','idle',f'if {{[winfo exists {tree}] && [winfo ismapped {tree}]}} {{focus -force {tree}}}')
    x=int(tkapp.call('winfo','rootx',combo));y=int(tkapp.call('winfo','rooty',combo))
    width=int(tkapp.call('winfo','width',combo));field_height=int(tkapp.call('winfo','height',combo))
    height=int(tkapp.call('winfo','reqheight',popup))
    above=int(tkapp.call('winfo','rooty',popup))<y
    top=y-height+2 if above else y+field_height-2
    tkapp.call('wm','geometry',popup,f'{width}x{height}+{x}+{top}')
    palette=window._dropdown_palette
    # Square only the joined corners; the field's outer corners stay native.
    for name,color in (('join_left',palette['ACCENT']),('join_right',palette['ACCENT']),
                       ('join_seam',palette['ENTRY']),('join_divider',palette['ACCENT'])):
        path=popup+'.'+name
        if not tkapp.call('winfo','exists',path):
            tkapp.call('frame',path,'-borderwidth',0,'-highlightthickness',0)
            tkapp.call('bind',path,'<Button-1>',f'ttk::combobox::Unpost {combo}')
        tkapp.call(path,'configure','-background',color)
    radius=min(6,width//2,height//2)
    edge_top=radius if above else 0
    edge_height=height-radius
    tkapp.call('place',popup+'.join_left','-x',0,'-y',edge_top,'-width',2,'-height',edge_height)
    tkapp.call('place',popup+'.join_right','-relx',1,'-y',edge_top,'-width',2,'-height',edge_height,'-anchor','ne')
    tkapp.call('place',popup+'.join_seam','-x',2,'-y',height-1 if above else 0,
               '-relwidth',1,'-width',-4,'-height',1)
    tkapp.call('place',popup+'.join_divider','-x',2,'-y',height-2 if above else 1,
               '-relwidth',1,'-width',-4,'-height',1)
    if not tkapp.call('winfo','exists',tree):
        has_scrollbar=tkapp.call('winfo','manager',popup+'.f.sb')=='grid'
        tkapp.call('grid','configure',popup+'.f.l','-padx',(9,1 if has_scrollbar else 9))
    for name in ('join_seam','join_divider','join_left','join_right'):tkapp.call('raise',popup+'.'+name)
    rounding=getattr(window,'_rounding',None)
    if rounding:rounding.join_dropdown(combo,popup,above)


class SmoothCombobox(ttk.Combobox):
    """Native dropdown behavior with a cancellable, lightweight hover fade."""
    def __init__(self,*args,**kwargs):
        kwargs.setdefault('style','Fade0.TCombobox')
        kwargs.setdefault('font','ShopDropdownFont')
        original_post=kwargs.pop('postcommand',None)
        super().__init__(*args,**kwargs)
        self._original_post=original_post
        self._search_text='';self._search_time=0
        self.configure(postcommand=self._prepare_picker)
        self._fade_value=0.0
        self._fade_after=None
        self._hover_suppressed=False
        self.bind('<<TraverseIn>>',lambda _:self._set_tab_focus(True),add='+')
        self.bind('<FocusOut>',lambda _:self._set_tab_focus(False),add='+')
        self.bind('<Return>',lambda _:(self.tk.call('ttk::combobox::Post',self._w),'break')[1])
        self.bind('<Enter>',self._hover_enter,add='+')
        self.bind('<Leave>',self._hover_leave,add='+')
        self.bind('<<ComboboxSelected>>',self._selection_finished,add='+')
        self.bind('<Destroy>',self._stop_fade,add='+')

    def _set_tab_focus(self,value):
        if getattr(self,'_tab_focus',False)==value:return
        self._tab_focus=value
        rounding=getattr(self._root(),'_rounding',None)
        if rounding:rounding.apply(self)

    def _prepare_picker(self):
        self._set_tab_focus(False)
        self.selection_clear()
        if callable(self._original_post):self._original_post()
        elif self._original_post:self.tk.call('uplevel','#0',self._original_post)
        popup=self.tk.call('ttk::combobox::PopdownWindow',self._w)
        self._picker=popup+'.f.picker'
        # The hidden native list keeps Tk's value/selection and grab protocol.
        # Its geometry reserves the same row height before Tk places the popup.
        linespace=tkfont.Font(master=self,font=self.cget('font')).metrics('linespace')
        row_height=int(ttk.Style(self).lookup('Dropdown.Treeview','rowheight'))
        padding=max(5,(row_height-linespace)//2)
        self.tk.call(popup+'.f.l','configure','-font',self.cget('font'),'-selectborderwidth',padding)
        if not self.tk.call('winfo','exists',self._picker):
            rounding=getattr(self._root(),'_rounding',None)
            if rounding:
                frame=rounding._widget(popup+'.f')
                picker=ttk.Treeview(frame,name='picker',show='tree',selectmode='browse',
                                    style='Dropdown.Treeview')
                picker._dropdown_picker=True
                def update_scroll(first,last):
                    self.tk.call(popup+'.f.sb','set',first,last)
                    picker._queue_row_paint()
                def paint_rows():
                    if picker.winfo_ismapped():rounding.refresh_tree_rows(picker)
                picker._queue_row_paint=paint_rows
                picker.bind('<<TreeviewSelect>>',lambda _e:paint_rows(),add='+')
                picker.configure(yscrollcommand=update_scroll)
            else:
                self.tk.call('ttk::treeview',self._picker,'-show','tree','-selectmode','browse',
                             '-style','Dropdown.Treeview','-yscrollcommand',(popup+'.f.sb','set'))
            for sequence,callback,args in (
                ('<Motion>',self._picker_hover,'%x %y'),
                ('<ButtonRelease-1>',self._picker_choose,''),
                ('<Return>',self._picker_choose,''),
                ('<Escape>',self._picker_cancel,''),
                ('<Tab>',lambda:self._picker_tab('next'),''),
                ('<Shift-Tab>',lambda:self._picker_tab('prev'),''),
                ('<KeyPress>',self._picker_typeahead,'%A')):
                command=self._register(callback)
                script=command+(' '+args if args else '')
                self.tk.call('bind',self._picker,sequence,f'if {{"[{script}]" == "break"}} break')
        self.tk.call(popup+'.f.sb','configure','-command',(self._picker,'yview'))
        children=self.tk.call(self._picker,'children','')
        if children:self.tk.call(self._picker,'delete',children)
        values=self.cget('values')
        for i,value in enumerate(values):
            self.tk.call(self._picker,'insert','','end','-id',f'v{i}','-text',value)
        self.tk.call(self._picker,'configure','-height',min(len(values),int(self.cget('height'))))
        self.tk.call(self._picker,'column','#0','-width',max(1,self.winfo_width()-4),'-stretch',True)
        if values:
            item=f'v{max(0,self.current())}'
            self.tk.call(self._picker,'selection','set',item);self.tk.call(self._picker,'focus',item)
            self.tk.call(self._picker,'see',item)
        self._search_text=''
        if (getattr(self._root(),'_rounding',None) and self.tk.call('tk','windowingsystem')=='win32'
            and not self.tk.call('winfo','ismapped',popup)):
            self.tk.call('wm','attributes',popup,'-alpha',0)

    def _picker_hover(self,x,y):
        item=self.tk.call(self._picker,'identify','row',int(x),int(y))
        if item and self.tk.call(self._picker,'selection')!=(item,):
            self.tk.call(self._picker,'selection','set',item);self.tk.call(self._picker,'focus',item)

    def _copy_picker_selection(self):
        selected=self.tk.call(self._picker,'selection')
        if not selected:return False
        index=int(selected[0][1:]);lb=self._w+'.popdown.f.l'
        self.tk.call(lb,'selection','clear',0,'end');self.tk.call(lb,'selection','set',index)
        return True

    def _picker_choose(self):
        if self._copy_picker_selection():self.tk.call('ttk::combobox::LBSelected',self._w+'.popdown.f.l')
        return 'break'

    def _picker_cancel(self):
        self.tk.call('ttk::combobox::Unpost',self._w);self.focus_set()
        return 'break'

    def _picker_tab(self,direction):
        self._copy_picker_selection()
        self.tk.call('ttk::combobox::LBTab',self._w+'.popdown.f.l',direction)
        return 'break'

    def _picker_typeahead(self,char):
        if not char or not char.isprintable():return
        now=perf_counter()
        self._search_text=(self._search_text+char if now-self._search_time<.7 else char).casefold()
        self._search_time=now
        for i,value in enumerate(self.cget('values')):
            if str(value).casefold().startswith(self._search_text):
                item=f'v{i}';self.tk.call(self._picker,'selection','set',item)
                self.tk.call(self._picker,'focus',item);self.tk.call(self._picker,'see',item)
                break
        return 'break'

    def _hover_enter(self,event):
        if not self._hover_suppressed:self._fade_to(1)

    def _hover_leave(self,event):
        self._hover_suppressed=False
        self._fade_to(0)

    def _selection_finished(self,event):
        # Tk restores keyboard focus after selection; that must not pin the
        # hover outline on. A new pointer entry can start the next hover fade.
        self._hover_suppressed=True
        self._fade_to(0)

    def _stop_fade(self,event=None):
        if event is not None and event.widget is not self:return
        if self._fade_after is not None:self.after_cancel(self._fade_after)
        self._fade_after=None

    def _fade_to(self,target):
        self._stop_fade()
        if self.instate(['disabled']):return
        start=self._fade_value;began=perf_counter()
        def draw():
            self._fade_after=None
            duration=0 if getattr(self.winfo_toplevel()._root(),'reduced_motion',False) else FADE_SECONDS
            progress=min(1,(perf_counter()-began)/duration) if duration else 1
            eased=progress*progress*(3-2*progress)
            self._fade_value=start+(target-start)*eased
            style=f'Fade{round(self._fade_value*FADE_STEPS)}.TCombobox'
            if self.cget('style')!=style:
                self.configure(style=style)
                rounding=getattr(self._root(),'_rounding',None)
                if rounding:rounding.apply(self)
            if progress<1:self._fade_after=self.after(8,draw)
        draw()


def modern_controls(window, palette):
    """Theme-aware ttk controls, preserving native keyboard and dropdown behavior."""
    style=ttk.Style(window)
    modern_checkbuttons(window,palette)
    modern_notebooks(window,palette)
    if 'ShopDropdownFont' not in tkfont.names(window):
        window._dropdown_font=tkfont.Font(root=window,name='ShopDropdownFont',family='Segoe UI',size=12)
    window._dropdown_palette=palette
    if not getattr(window,'_joined_popup_binding',None):
        def activate(event):
            event.widget.invoke()
            return 'break'
        for kind in ('Button','TButton','TCheckbutton','TRadiobutton','Checkbutton','Radiobutton'):
            for key in ('<Return>','<KP_Enter>'):
                window.bind_class(kind,key,activate)
        window._joined_popup_binding=window.bind_class('ComboboxPopdown','<Map>',
            lambda event:show_dropdown_popup(window,event),add='+')
    images=getattr(window,'_control_images',{})
    def image(name,width,height,color):
        picture=images.get(name)
        if picture is None:
            picture=tk.PhotoImage(master=window,width=width,height=height)
            images[name]=picture
        picture.blank()
        if name=='arrow':
            for offset in range(4):
                for x in (3+offset,9-offset):picture.put(color,(x,4+offset))
        else:
            rgb=tuple(value//257 for value in window.winfo_rgb(color))
            radius=5
            pixels=[]
            for y in range(height):
                for x in range(width):
                    coverage=0
                    for dy in (.125,.375,.625,.875):
                        for dx in (.125,.375,.625,.875):
                            px=min(x+dx,width-x-dx,radius)
                            py=min(y+dy,height-y-dy,radius)
                            coverage+=(radius-px)**2+(radius-py)**2<=radius**2
                    pixels.extend((*rgb,round(255*coverage/16)))
            rounded=rgba_photo(window,width,height,pixels)
            picture.tk.call(str(picture),'copy',str(rounded))
        return picture
    thumb=image('thumb',12,24,palette['MUTED'])
    active=image('thumb_active',12,24,palette['ACCENT'])
    horizontal=image('hthumb',24,12,palette['MUTED'])
    hactive=image('hthumb_active',24,12,palette['ACCENT'])
    arrow=image('arrow',13,12,palette['INK'])
    elements=style.element_names()
    for name,normal,hover,border,sticky in (
            ('Shop.Vertical.thumb',thumb,active,(4,5),'ns'),
            ('Shop.Horizontal.thumb',horizontal,hactive,(5,4),'ew')):
        if name not in elements:
            style.element_create(name,'image',normal,('pressed',hover),('active',hover),
                                 border=border,sticky=sticky)
    if 'Shop.downarrow' not in elements:
        style.element_create('Shop.downarrow','image',arrow,sticky='e')
    if 'Shop.Combobox.field' not in elements:
        # Native border drawing avoids tiling a tiny image over a wide popup.
        style.element_create('Shop.Combobox.field','from','clam','Entry.field')
        style.element_create('Shop.Combobox.popup','from','clam','border')
    for direction in ('Vertical','Horizontal'):
        sticky='ns' if direction=='Vertical' else 'ew'
        style.layout(direction+'.TScrollbar',[(direction+'.Scrollbar.trough',
            {'sticky':'nswe','children':[('Shop.'+direction+'.thumb',{'sticky':sticky,'expand':True})]})])
        style.configure(direction+'.TScrollbar',background=palette['SURFACE'],
            troughcolor=palette['SURFACE'],borderwidth=0,relief='flat',width=12)
    style.layout('TCombobox',[('Shop.Combobox.field',{'sticky':'nswe','children':[
        ('Shop.downarrow',{'side':'right','sticky':'e'}),
        ('Combobox.padding',{'expand':True,'sticky':'nswe','children':[
            ('Combobox.textarea',{'sticky':'nswe'})]})]})])
    style.configure('TCombobox',padding=(9,6),borderwidth=1,relief='solid',background=palette['ENTRY'],
        bordercolor=palette['BORDER'],lightcolor=palette['ENTRY'],darkcolor=palette['ENTRY'])
    style.map('TCombobox',bordercolor=[('pressed',palette['ACCENT']),('focus',palette['ACCENT']),('hover',palette['ACCENT']),('active',palette['ACCENT'])])
    style.map('TCombobox',fieldbackground=[('readonly',palette['ENTRY']),('!disabled',palette['ENTRY'])],
        background=[('disabled',palette['ENTRY']),('pressed',palette['ENTRY']),('active',palette['ENTRY']),('!disabled',palette['ENTRY'])],
        lightcolor=[('!disabled',palette['ENTRY'])],darkcolor=[('!disabled',palette['ENTRY'])],
        selectbackground=[('!disabled',palette['ENTRY'])],selectforeground=[('!disabled',palette['INK'])],
        foreground=[('!disabled',palette['INK'])])
    style.map('Search.TEntry',bordercolor=[('focus',palette['ACCENT'])])
    style.configure('Search.TEntry',padding=(9,6),borderwidth=1,relief='solid',
        fieldbackground=palette['ENTRY'],foreground=palette['INK'],insertcolor=palette['INK'],
        bordercolor=palette['BORDER'],lightcolor=palette['ENTRY'],darkcolor=palette['ENTRY'])
    low=tuple(int(palette['BORDER'][i:i+2],16) for i in (1,3,5))
    high=tuple(int(palette['ACCENT'][i:i+2],16) for i in (1,3,5))
    for step in range(FADE_STEPS+1):
        color='#'+''.join(f'{round(a+(b-a)*step/FADE_STEPS):02x}' for a,b in zip(low,high))
        style.configure(f'Fade{step}.TCombobox',bordercolor=color)
        style.map(f'Fade{step}.TCombobox',bordercolor=[('disabled',palette['BORDER']),
            ('pressed',palette['ACCENT']),('!disabled',color)])
    style.layout('ComboboxPopdownFrame',[('Shop.Combobox.popup',{'sticky':'nswe'})])
    style.configure('ComboboxPopdownFrame',padding=1,borderwidth=1,relief='solid',
        background=palette['ENTRY'],bordercolor=palette['ACCENT'],
        lightcolor=palette['ACCENT'],darkcolor=palette['ACCENT'])
    row_height=max(32,tkfont.nametofont('ShopDropdownFont',root=window).metrics('linespace')+11)
    style.layout('Dropdown.Treeview',[('Treeview.treearea',{'sticky':'nswe'})])
    style.configure('Dropdown.Treeview',font='ShopDropdownFont',rowheight=row_height,
        indent=0,borderwidth=0,padding=0,background=palette['ENTRY'],fieldbackground=palette['ENTRY'],foreground=palette['INK'],
        bordercolor=palette['ENTRY'],lightcolor=palette['ENTRY'],darkcolor=palette['ENTRY'])
    style.layout('Dropdown.Treeview.Item',[('Treeitem.padding',{'sticky':'nswe',
        'children':[('Treeitem.text',{'sticky':'nswe'})]})])
    style.configure('Dropdown.Treeview.Item',padding=(9,0))
    style.map('Dropdown.Treeview',background=[('selected',palette['SELECTED'])],foreground=[('selected',palette['INK'])])
    # Keep the native backing list consistent with the visible option picker.
    window.option_add('*TCombobox*Listbox.background',palette['ENTRY'])
    window.option_add('*TCombobox*Listbox.foreground',palette['INK'])
    window.option_add('*TCombobox*Listbox.selectBackground',palette['SELECTED'])
    window.option_add('*TCombobox*Listbox.selectForeground',palette['INK'])
    window.option_add('*TCombobox*Listbox.relief','flat')
    window.option_add('*TCombobox*Listbox.borderWidth',0)
    window._control_images=images

EST = timezone(timedelta(hours=-5), 'EST')


class AutoScrollbar(ttk.Scrollbar):
    """Only occupy space when the associated view actually overflows."""
    def pack(self, **kwargs):
        # A thumb at either limit must clear the parent's corner overlays.
        if isinstance(self.master, RoundedFrame):
            if str(self.cget('orient')) == 'vertical':
                kwargs.setdefault('pady', self.master._round_radius)
                kwargs.setdefault('padx', 1)
            else:
                kwargs.setdefault('padx', self.master._round_radius)
                kwargs.setdefault('pady', 1)
        self._pack_options = kwargs

    def grid(self, **kwargs):
        self._grid_options=kwargs

    def set(self, first, last):
        needed = float(first) > 0.00001 or float(last) < 0.99999
        if needed and not self.winfo_manager():
            if hasattr(self,'_grid_options'):super().grid(**self._grid_options)
            else:super().pack(**getattr(self, '_pack_options', {}))
        elif not needed and self.winfo_manager():
            if self.winfo_manager()=='grid':self.grid_remove()
            else:self.pack_forget()
        super().set(first, last)


def scroll_if_needed(canvas, amount):
    first, last = canvas.yview()
    if last-first < 0.99999:
        canvas.yview_scroll(amount, 'units')
    return 'break'


def bind_view_wheel(view, *areas):
    """Route wheel input over these widgets to the associated popup view."""
    def wheel(event):
        delta = event.delta
        upward = delta > 0 or event.num == 4
        steps = max(1, abs(delta) // 120)
        if isinstance(view, ttk.Treeview):
            view._before_row_scroll()
        return scroll_if_needed(view, (-2 if upward else 2) * steps)

    def bind_area(widget):
        if getattr(widget, '_decoration', False) or isinstance(widget, tk.Toplevel):
            return
        # Handle the wheel before class bindings can change a field's value.
        for sequence in ('<MouseWheel>', '<Button-4>', '<Button-5>'):
            widget.bind(sequence, wheel, add='+')
        for child in widget.winfo_children():
            bind_area(child)

    for area in areas:
        bind_area(area)


def display_datetime(value, *, utc=False):
    """Display dates and timestamps consistently in fixed UTC-05:00 EST.

    Date-only records have no recorded time and display local midnight.
    """
    if not isinstance(value, str):
        return value
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return value
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc if utc and len(value)>10 else EST)
    return parsed.astimezone(EST).strftime('%m-%d-%Y %H:%M:%S EST')


def title_label(value):
    import re
    text=re.sub(r'\bPOs\b','POSACRONYM',str(value))
    text=re.sub(r'([a-z0-9])([A-Z])',r'\1 \2',text).replace('_',' ')
    text=re.sub(r'([A-Z])([A-Z][a-z])',r'\1 \2',text)
    words=text.title().split()
    result=' '.join('POs' if w.lower()=='posacronym' else w.upper() if w.lower() in ('id','po','cad','uuid','est') else w for w in words)
    result=re.sub(r'yyyy-mm-dd','YYYY-MM-DD',result,flags=re.I)
    result=re.sub(r'\b(id|po|cad|uuid|est)\b',lambda match:match[0].upper(),result,flags=re.I)
    return re.sub(r'\bP Os\b','POs',result)


def button_colors(widget,background,foreground=None):
    """Keep native normal/active drawing and corner colours on the same base."""
    in_sidebar = getattr(widget,'_sidebar_hover_group',None) is not None
    hovered = in_sidebar and getattr(widget,'_hover_active',False)
    widget._normal_bg=background;widget._normal_active_bg=background;widget._hover_active=hovered
    shown = darken_color(background) if hovered else background
    options={'fg':foreground} if foreground else {}
    if not in_sidebar or widget.cget('bg')!=shown or widget.cget('activebackground')!=shown or options:
        widget.configure(bg=shown,activebackground=shown,**options)
    rounding=getattr(widget._root(),'_rounding',None)
    if rounding:rounding.apply(widget)


def hover_button(widget, *, sidebar=None):
    if getattr(widget,'_hover_installed',False):return
    widget._hover_installed=True
    widget._sidebar_hover_group=sidebar
    if sidebar is not None:
        widget._normal_bg=widget.cget('bg')
        widget._normal_active_bg=widget.cget('bg')
        widget.configure(activebackground=widget._normal_bg)
    def paint(button, hovered):
        button._hover_active=hovered
        shade=darken_color(button._normal_bg) if hovered else button._normal_bg
        button.configure(bg=shade,activebackground=shade)
        rounding=getattr(button._root(),'_rounding',None)
        if rounding:rounding.apply(button,repaint=False)
    def enter(_):
        if getattr(widget,'_selection_action',False) or widget.cget('state')=='disabled':return
        if getattr(widget,'_hover_active',False):return
        if sidebar is not None:
            previous=getattr(sidebar,'_hover_button',None)
            if previous is not None and previous is not widget and previous.winfo_exists():
                paint(previous,False)
            sidebar._hover_button=widget
            paint(widget,True)
            return
        widget._hover_active=True
        base=widget.cget('bg');widget._normal_bg=base
        rgb=widget.winfo_rgb(base)
        widget._normal_active_bg=widget.cget('activebackground')
        shade='#'+''.join(f'{int(c/257*.88):02x}' for c in rgb)
        widget.configure(bg=shade,activebackground=shade)
    def leave(_):
        if getattr(widget,'_selection_action',False):return
        if sidebar is not None:
            if getattr(sidebar,'_hover_button',None) is widget:
                sidebar._hover_button=None
                paint(widget,False)
            return
        widget._hover_active=False
        if hasattr(widget,'_normal_bg'):widget.configure(bg=widget._normal_bg,activebackground=getattr(widget,'_normal_active_bg',widget.cget('activebackground')))
    widget.bind('<Enter>',enter,add='+');widget.bind('<Leave>',leave,add='+')
    # Crossing into a decorative corner remains inside the same button.
    # Tcl exposes the crossing detail that Tkinter's Event does not include.
    widget.bind('<Leave>','if {"%d" eq "NotifyInferior"} {break}\n'+widget.bind('<Leave>'))


def selection_action(button, tree, eligible, neutral, accent, ink):
    """Enable an action only for eligible selected rows; share the dropdown fade."""
    button._selection_action=True
    state={'after':None,'value':0.0}
    def cancel(_event=None):
        if state['after'] is not None:button.after_cancel(state['after'])
        state['after']=None
    def update(_event=None):
        chosen=tree.selection() if tree else ()
        record=getattr(tree,'records',{}).get(chosen[0]) if chosen else None
        enabled=bool(record and eligible(record))
        button.configure(state='normal' if enabled else 'disabled',disabledforeground=ink)
        cancel();start=state['value'];began=perf_counter()
        def draw():
            state['after']=None
            duration=0 if getattr(button._root(),'reduced_motion',False) else FADE_SECONDS
            p=min(1,(perf_counter()-began)/duration) if duration else 1
            state['value']=start+(float(enabled)-start)*p*p*(3-2*p)
            color='#'+''.join(f'{round(int(neutral[i:i+2],16)+(int(accent[i:i+2],16)-int(neutral[i:i+2],16))*state["value"]):02x}' for i in (1,3,5))
            button.configure(bg=color,activebackground=color,fg='white' if enabled else ink)
            rounding=getattr(button._root(),'_rounding',None)
            if rounding:rounding.apply(button)
            if p<1:state['after']=button.after(8,draw)
        draw()
    if tree:tree.bind('<<TreeviewSelect>>',update,add='+')
    button.bind('<Destroy>',cancel,add='+')
    update()


def password_entry(parent, variable, *, bg, fg):
    """A centred password field with a keyboard-accessible eye toggle."""
    frame=tk.Frame(parent,bg=parent.cget('bg'))
    style=ttk.Style(parent)
    style.configure('Password.Search.TEntry',padding=(34,6,34,6))
    entry=ttk.Entry(frame,textvariable=variable,font='ShopDropdownFont',style='Password.Search.TEntry',show='\u2022',justify='center')
    entry._is_password=True
    entry.pack(fill='both',expand=True)
    images=[eye_icon(parent,fg),eye_icon(parent,fg,visible=True)]
    def toggle():
        visible=bool(entry.cget('show'))
        entry.configure(show='' if visible else '\u2022')
        reveal.configure(image=images[int(visible)])
        reveal.accessible_name='Hide Password' if visible else 'Show Password'
    reveal=tk.Button(frame,text='',image=images[0],command=toggle,takefocus=True,
                     bg=bg,fg=fg,activebackground=bg,activeforeground=fg,bd=0,
                     relief='flat',highlightthickness=0,padx=2,pady=2,cursor='hand2')
    reveal._round_outside=bg
    reveal._icon_images=images
    reveal.accessible_name='Show Password'
    reveal.place(relx=1,rely=.5,x=-6,anchor='e',width=26,height=26)
    reveal.bind('<Return>',lambda e:(toggle(),'break')[1])
    frame.focus_set=entry.focus_set
    frame.icursor=entry.icursor
    frame.entry=entry;frame.reveal=reveal
    return frame


def table_hover(tree):
    window=tree.winfo_toplevel()
    if not hasattr(window,'_click_away_tables'):
        from weakref import WeakSet
        window._click_away_tables=WeakSet()

        def clear_outside(event):
            clicked=event.widget
            if not isinstance(clicked,tk.Widget):return
            focus_path=str(window.tk.call('focus'))
            try:focused=window.nametowidget(focus_path) if focus_path else None
            except KeyError:focused=None
            if (focused is not clicked and isinstance(focused,ttk.Entry)
                and getattr(focused,'accessible_name','')=='Search'):
                focused.selection_clear()
                if not isinstance(clicked,(tk.Entry,ttk.Entry,ttk.Combobox,ttk.Treeview)):
                    window.focus_set()
            if isinstance(clicked,(tk.Button,ttk.Button,ttk.Scrollbar)):
                return  # Action buttons still need the selected record.
            for table in window._click_away_tables:
                if table.winfo_ismapped() and (clicked is not table or table.identify_region(event.x,event.y)=='nothing'):
                    table.selection_remove(*table.selection())
                    table.focus('')
                    table._hover_refresh(None)
                    if focused is table and str(window.tk.call('focus'))==str(table):
                        window.focus_set()

        window.bind('<Button-1>',clear_outside,add='+')
    window._click_away_tables.add(tree)
    pending=None
    rounding=getattr(tree._root(),'_rounding',None)

    def paint():
        nonlocal pending
        pending=None
        rounding.refresh_tree_rows(tree)

    def queue_paint():
        nonlocal pending
        if rounding and pending is None:
            pending=tree.after_idle(paint)

    def move(y):
        tree._hover_y=y
        old=getattr(tree,'_hover_row','')
        row=tree.identify_row(y) if y is not None else ''
        if old==row:return
        # Unmap the old masks before Tk repaints the tagged row. Never move
        # a still-visible corner window to another row.
        if rounding:rounding.clear_tree_row_corners(tree,hover_only=True)
        if old and tree.exists(old):
            tree.item(old,tags=tuple(tag for tag in tree.item(old,'tags') if tag!='hover'))
        if row:
            tree.item(row,tags=(*tree.item(row,'tags'),'hover'))
        tree._hover_row=row
        queue_paint()

    def cancel(_event):
        nonlocal pending
        if pending is not None:
            tree.after_cancel(pending)
            pending=None

    def before_scroll(_event=None):
        if rounding and getattr(tree,'_aa_rows',None):
            rounding.clear_tree_row_corners(tree)
            queue_paint()

    tree._hover_refresh=move
    tree._queue_row_paint=queue_paint
    tree._before_row_scroll=before_scroll
    # Run before the native Treeview bindings move any rows.
    for sequence in ('<MouseWheel>','<Button-4>','<Button-5>',
                     '<Up>','<Down>','<Left>','<Right>','<Prior>','<Next>','<Home>','<End>'):
        tree.bind(sequence,before_scroll,add='+')
    for sequence in ('<Enter>','<Motion>'):
        tree.bind(sequence,lambda event:move(event.y),add='+')
    tree.bind('<Leave>',lambda _:move(None),add='+')
    tree.bind('<Unmap>',lambda _:move(None),add='+')
    tree.bind('<Leave>','if {"%d" eq "NotifyInferior"} {break}\n'+tree.bind('<Leave>'))
    tree.bind('<Destroy>',cancel,add='+')


def rounded_scroll(tree,scrollbar):
    view=tree.xview if str(scrollbar.cget('orient'))=='horizontal' else tree.yview

    def scroll(*args):
        tree._before_row_scroll()
        view(*args)

    scrollbar.configure(command=scroll)
    previous=None

    def update(first,last):
        nonlocal previous
        fractions=(first,last)
        if fractions!=previous:
            previous=fractions
            # Also cover native/scripted scrolling that bypasses the scrollbar
            # command. Clear before the next paint uses the new viewport.
            tree._before_row_scroll()
        scrollbar.set(first,last)
        if getattr(tree,'_hover_y',None) is not None:
            tree._hover_refresh(tree._hover_y)
        tree._queue_row_paint()
    return update


def darken_color(value):
    return '#'+''.join(f'{int(int(value[i:i+2],16)*.88):02x}' for i in (1,3,5))
