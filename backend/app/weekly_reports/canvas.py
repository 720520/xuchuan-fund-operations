"""Versioned single-page layout; no arbitrary HTML, CSS, URLs or financial overrides."""
import base64
import struct
from typing import Literal
from pydantic import Field, model_validator
from .schemas import ReportModel

Color = str


class CanvasNode(ReportModel):
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")
    kind: Literal['text', 'shape', 'image', 'metric', 'chart']
    x: float = Field(ge=0, le=1280, allow_inf_nan=False)
    y: float = Field(ge=0, le=1810, allow_inf_nan=False)
    width: float = Field(ge=40, le=1280, allow_inf_nan=False)
    height: float = Field(ge=30, le=1810, allow_inf_nan=False)
    text: str = Field(default='', max_length=8000)
    binding: Literal['unit_nav', 'accumulated_nav', 'annualized', 'sharpe', 'product_name', 'report_date', 'product_code', 'share_label', 'inception_date', 'manager_name', 'strategy_text', 'terms_text'] = 'unit_nav'
    src: str = Field(default='', max_length=1600000)
    font_size: int = Field(default=24, ge=12, le=96)
    bold: bool = False
    show_label: bool = True
    align: Literal['left', 'center', 'right'] = 'left'
    color: str = Field(default='#263344', pattern=r'^#[0-9a-fA-F]{6}$')
    fill: str = Field(default='#ffffff', pattern=r'^#[0-9a-fA-F]{6}$')
    transparent: bool = True
    border_color: str = Field(default='#dce3ec', pattern=r'^#[0-9a-fA-F]{6}$')
    border_width: int = Field(default=0, ge=0, le=12)
    radius: int = Field(default=0, ge=0, le=640)
    locked: bool = False

    @model_validator(mode='after')
    def image_source(self):
        if self.kind == 'image':
            prefix = 'data:image/png;base64,'
            if not self.src.startswith(prefix):
                raise ValueError('图片须为内嵌PNG')
            try:
                data = base64.b64decode(self.src[len(prefix):], validate=True)
                if data[:8] != b'\x89PNG\r\n\x1a\n' or data[12:16] != b'IHDR':
                    raise ValueError()
                w, h = struct.unpack('>II', data[16:24])
                if not (1 <= w <= 4096 and 1 <= h <= 4096):
                    raise ValueError()
            except (ValueError, struct.error):
                raise ValueError('图片格式或尺寸无效')
        elif self.src:
            raise ValueError('仅图片元素可包含图片')
        if self.kind == 'chart' and (self.width < 320 or self.height < 200):
            raise ValueError('净值图至少320×200')
        return self


class CanvasLayout(ReportModel):
    version: Literal[1] = 1
    width: Literal[1280] = 1280
    height: Literal[1810] = 1810
    background: str = Field(default='#ffffff', pattern=r'^#[0-9a-fA-F]{6}$')
    show_source_footer: bool = True
    nodes: list[CanvasNode] = Field(max_length=60)

    @model_validator(mode='after')
    def bounds(self):
        if len({n.id for n in self.nodes}) != len(self.nodes):
            raise ValueError('元素ID不能重复')
        if sum(len(n.src) for n in self.nodes) > 3000000:
            raise ValueError('画布图片总大小超过限制，请压缩图片')
        content_height = self.height - (110 if self.show_source_footer else 0)
        for node in self.nodes:
            if node.x + node.width > self.width + .01 or node.y + node.height > content_height + .01:
                raise ValueError('元素超出画布或覆盖底部来源说明')
        return self
