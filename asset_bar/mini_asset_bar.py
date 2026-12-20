import math
from typing import Optional

from .. import colors, ui_bgl
from ..bl_ui_widgets.bl_ui_button import BL_UI_Button
from ..bl_ui_widgets.bl_ui_label import BL_UI_DuoLabel, BL_UI_Label
from ..bl_ui_widgets.bl_ui_widget import BL_UI_Widget


def price_area_height(text_size, price_rows=1):
    """Return the space reserved under a mini thumbnail for its price bubbles."""
    return price_rows * text_size + 12 + (price_rows - 1) * 7


def mini_bar_layout(
    count,
    tile_size,
    width,
    height,
    mouse_x,
    mouse_y,
    text_size=12,
    price_rows=1,
    x_bounds=None,
):
    margin = 8
    header = max(28, text_size + 16)
    row_height = tile_size + price_area_height(text_size, price_rows)
    # Keep clear of side panels (toolbar, sidebar) the way the main bar does.
    min_x, max_x = x_bounds if x_bounds is not None else (0, width)
    columns = max(1, min(count, int((max_x - min_x - margin * 4) // tile_size)))
    rows = max(
        1,
        min(
            math.ceil(count / columns),
            int((height - header - margin * 4) // row_height),
        ),
    )
    panel_width = columns * tile_size + margin * 2
    panel_height = rows * row_height + header + margin * 2
    left = max(
        min_x + margin, min(mouse_x - tile_size / 2, max_x - panel_width - margin)
    )
    top = max(
        margin, min(mouse_y - header - tile_size / 2, height - panel_height - margin)
    )
    return left, top, panel_width, panel_height, columns, rows


def mini_bar_vertical_layout(
    count: int,
    tile_size: int,
    width: int,
    height: int,
    anchor_x: float,
    anchor_y: float,
    text_size: int = 12,
    price_rows: int = 1,
    x_bounds: Optional[tuple] = None,
) -> tuple:
    """Lay out a single-column mini bar whose first tile covers the anchor tile.

    The anchor is the top-left corner of the hovered parent tile in top-down
    coordinates, so the cursor stays inside the panel when it opens.

    Args:
        count: Number of assets in the bar.
        tile_size: Size of one tile in pixels.
        width: Available width in pixels.
        height: Available height in pixels.
        anchor_x: Left edge of the parent tile.
        anchor_y: Top edge of the parent tile (top-down).
        text_size: Text size used for the header and prices.
        price_rows: Number of price rows under each tile.
        x_bounds: Optional ``(min_x, max_x)`` free of side panels.

    Returns:
        Tuple ``(left, top, width, height, columns, rows)``.
    """
    margin = 8
    header = max(28, text_size + 16)
    row_height = tile_size + price_area_height(text_size, price_rows)
    rows = max(1, min(count, int((height - header - margin * 4) // row_height)))
    panel_width = tile_size + margin * 2
    panel_height = rows * row_height + header + margin * 2
    min_x, max_x = x_bounds if x_bounds is not None else (0, width)
    left = max(min_x + margin, min(anchor_x - margin, max_x - panel_width - margin))
    top = max(margin, min(anchor_y - header, height - panel_height - margin))
    return left, top, panel_width, panel_height, 1, rows


def fit_label(text, width, size):
    text = str(text).replace("\n", " ")
    if ui_bgl.get_text_size(1, text, size)[0] <= width:
        return text
    suffix_word = text.rsplit(" ", 1)[-1]
    if (
        suffix_word != text
        and ui_bgl.get_text_size(1, "..." + suffix_word, size)[0] <= width
    ):
        prefix = text[: -len(suffix_word)].rstrip()
        while prefix:
            shortened = prefix + "..." + suffix_word
            if ui_bgl.get_text_size(1, shortened, size)[0] <= width:
                return shortened
            prefix = prefix[:-1].rstrip()
        return "..." + suffix_word
    count = len(text)
    while count > 0:
        count -= 1
        prefix = (count + 1) // 2
        suffix = count // 2
        shortened = text[:prefix] + "..." + (text[-suffix:] if suffix else "")
        if ui_bgl.get_text_size(1, shortened, size)[0] <= width:
            return shortened
    return ""


def price_bubble_style(asset):
    if asset.get("isPrivate"):
        return " Private ", "", colors.GRAY
    if asset.get("isFree"):
        return " Free ", "", colors.GREEN_PRICE
    if asset.get("isForSale"):
        if asset.get("canDownload"):
            return " Purchased ", "", colors.PURPLE_PRICE
        price = asset.get("userPrice")
        original = asset.get("basePrice")
        if price is not None and original is not None and str(price) != str(original):
            return f" ${price} ", f" (${original}) ", colors.PURPLE_PRICE
        price = price if price is not None else original
        return (
            (f" ${price} " if price is not None else " Paid "),
            "",
            colors.PURPLE_PRICE,
        )
    if asset.get("assetType") == "addon":
        return " Full Plan ", "", colors.ORANGE_FULL
    return asset.get("mini_label", ""), "", colors.GRAY


class MiniAssetBar:
    def __init__(
        self,
        context,
        assets,
        title,
        tile_size,
        thumbnail_size,
        mouse_x,
        mouse_y,
        set_thumbnail,
        on_select,
        on_context=None,
        text_size=12,
        on_hover=None,
        on_hover_exit=None,
        corner_radius=20,
        anchor=None,
        on_drag=None,
        x_bounds=None,
        show_names=False,
    ):
        self.context = context
        self.assets = list(assets)
        self.title = title
        self.tile_size = tile_size
        self.thumbnail_size = thumbnail_size
        self.text_size = text_size
        self.corner_radius = corner_radius
        self.header_height = max(28, text_size + 16)
        # Names instead of prices under the tiles, e.g. for the assets of a
        # collection, which is sold as a whole.
        self.show_names = show_names
        self.price_rows = 1
        for asset in [] if show_names else self.assets:
            current, original, background = price_bubble_style(asset)
            if (
                original
                and ui_bgl.get_text_size(1, current + original, text_size)[0] + 4
                > tile_size - 8
            ):
                self.price_rows = 2
        self.label_height = price_area_height(text_size, self.price_rows)
        self.set_thumbnail = set_thumbnail
        self.on_hover = on_hover
        self.on_hover_exit = on_hover_exit
        self.hovered_button = None
        self.on_select = on_select
        # Called on press, so a tile can be dragged out of the bar.
        self.on_drag = on_drag
        self.pressed_button = None
        # Leaving the bar closes it only once the cursor has been inside.
        self.entered = False
        self.on_context = on_context
        self.offset = 0
        # With an anchor (the hovered parent tile) the bar opens as a vertical
        # list over that tile; otherwise it is a grid around the cursor.
        self.vertical = anchor is not None
        layout = mini_bar_vertical_layout if self.vertical else mini_bar_layout
        x, y = anchor if self.vertical else (mouse_x, mouse_y)
        self.rect = layout(
            len(assets),
            tile_size,
            context.region.width,
            context.area.height,
            x,
            y,
            text_size,
            self.price_rows,
            x_bounds,
        )
        self.widgets = []
        self.buttons = []
        self.build_widgets()

    def build_widgets(self):
        left, top, width, height, columns, rows = self.rect
        panel = BL_UI_Widget(left, top, width, height)
        panel.bg_color = (0.08, 0.08, 0.08, 0.98)
        panel.use_rounded_background = True
        panel.background_corner_radius = self.corner_radius
        panel.active = False
        title_inset = max(8, self.corner_radius)
        title = BL_UI_Label(
            left + title_inset,
            top + 6,
            max(0, width - 2 * title_inset),
            self.text_size + 2,
        )
        title.text_size = self.text_size
        title.text = fit_label(self.title, title.width, self.text_size)
        self.widgets = [panel, title]
        self.buttons = []
        for slot, asset in enumerate(
            self.assets[self.offset : self.offset + columns * rows]
        ):
            x = left + 8 + (slot % columns) * self.tile_size
            y = (
                top
                + self.header_height
                + (slot // columns) * (self.tile_size + self.label_height)
            )
            button = BL_UI_Button(
                x, y, self.tile_size, self.tile_size + self.label_height
            )
            button.text = ""
            button.bg_color = (0.15, 0.15, 0.15, 1.0)
            button.hover_bg_color = (0.24, 0.24, 0.24, 1.0)
            button.use_rounded_background = True
            button.background_corner_radius = 12.0
            button.image_corner_radius = 12.0
            button.asset_data = asset
            padding = (self.tile_size - self.thumbnail_size) / 2
            button.set_image_size((self.thumbnail_size, self.thumbnail_size))
            button.set_image_position((padding, padding))
            self.set_thumbnail(button, asset)
            button.set_mouse_down(self.start_drag if self.on_drag else self.select)
            button.set_mouse_enter(self.hover)
            button.set_mouse_exit(self.exit_hover)
            if self.on_context:
                button.set_mouse_down_right(self.show_context)
            # The name lives in the header (updated on hover), so only the
            # price is shown under each thumbnail.
            self.buttons.append(button)
            self.widgets.append(button)
            self.widgets.extend(
                self.price_widgets(asset, x + 4, y + self.tile_size + 4)
            )
        self.hovered_button = None
        for widget in self.widgets:
            widget.init(self.context)

    def name_widget(self, asset, x, y):
        width = self.tile_size - 8
        name = BL_UI_Label(x + width // 2, y, width, self.text_size + 2)
        name.text_size = self.text_size
        name.text = fit_label(
            asset.get("displayName") or asset.get("name", ""), width, self.text_size
        )
        name.text_color = colors.TEXT_DIM
        name._halign = "CENTER"
        return name

    def price_widgets(self, asset, x, y):
        if self.show_names:
            return [self.name_widget(asset, x, y)]
        current, original, background = price_bubble_style(asset)
        width = self.tile_size - 8
        wrap = (
            original
            and ui_bgl.get_text_size(1, current + original, self.text_size)[0] + 4
            > width
        )
        price = BL_UI_DuoLabel(x, y, width, self.text_size + 2)
        price.text_size = self.text_size
        price.text_a = fit_label(current, width, self.text_size)
        price.text_b = "" if wrap else original
        price.text_a_color = colors.WHITE
        price.text_b_color = colors.TEXT_DIM
        price.use_rounded_background = True
        price.background_corner_radius = "50%"
        price.segment_backgrounds = True
        price.segment_background_color_a = background
        price.segment_background_color_b = background
        price.strikethrough_b = bool(original) and not wrap
        widgets = [price]
        if wrap:
            previous = BL_UI_DuoLabel(
                x, y + self.text_size + 7, width, self.text_size + 2
            )
            previous.text_size = self.text_size
            previous.text_a = fit_label(original, width, self.text_size)
            previous.text_b = ""
            previous.text_a_color = colors.TEXT_DIM
            previous.use_rounded_background = True
            previous.background_corner_radius = "50%"
            previous.segment_backgrounds = True
            previous.segment_background_color_a = background
            previous.strikethrough_a = True
            widgets.append(previous)
        return widgets

    def hover(self, widget):
        self.widgets[1].text = fit_label(
            widget.asset_data.get("displayName", widget.asset_data.get("name", "")),
            self.widgets[1].width,
            self.text_size,
        )
        self.hovered_button = widget
        if self.on_hover:
            self.on_hover(widget)

    def exit_hover(self, widget):
        if self.hovered_button is widget:
            self.hovered_button = None
            if self.on_hover_exit:
                self.on_hover_exit(widget)

    def contains(self, mouse_x, mouse_y):
        left, top, width, height, columns, rows = self.rect
        return left <= mouse_x <= left + width and top <= mouse_y <= top + height

    def select(self, widget):
        # Act on release: a dialog opened mid-click (on press) closes again at once.
        self.pressed_button = widget

    def start_drag(self, widget):
        self.on_drag(widget.asset_data)

    def refresh_thumbnails(self):
        for button in self.buttons:
            self.set_thumbnail(button, button.asset_data)

    def show_context(self, widget):
        self.on_context(widget.asset_data)

    def handle_event(self, event):
        if event.type in {"WHEELUPMOUSE", "WHEELDOWNMOUSE"}:
            columns, rows = self.rect[4:]
            delta = columns if event.type == "WHEELDOWNMOUSE" else -columns
            max_offset = max(
                0, math.ceil(len(self.assets) / columns) * columns - columns * rows
            )
            offset = max(0, min(self.offset + delta, max_offset))
            if offset != self.offset:
                self.offset = offset
                return "REBUILD"
        for button in self.buttons:
            if button.handle_event(event):
                break
        if event.type == "LEFTMOUSE" and event.value == "RELEASE":
            pressed, self.pressed_button = self.pressed_button, None
            if pressed is not None and pressed is self.hovered_button:
                self.on_select(pressed.asset_data)
        return "HANDLED"
