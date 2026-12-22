"""Versioned canvas layout; no arbitrary HTML, CSS, URLs or financial overrides."""
import base64
import struct
from typing import Literal
from pydantic import Field, model_validator
from .schemas import ReportModel

BINDING = r'^(unit_nav|accumulated_nav|annualized|sharpe|product_name|report_date|product_code|share_label|inception_date|manager_name|strategy_text|terms_text|net_assets|total_shares|mtd|qtd|month|calmar|volatility|week|three_months|six_months|ytd|one_year|since|drawdown_ytd|drawdown_since|custom_[0-9a-f]{32})$'
COLOR = r"^#[0-9a-fA-F]{6}$"


class TableCell(ReportModel):
    text: str = Field("", max_length=400)
    binding: str | None = Field(None, pattern=BINDING)
    colspan: int = Field(1, ge=1, le=12)
    rowspan: int = Field(1, ge=1, le=20)
    places: int | None = Field(None, ge=0, le=8)
    grouped: bool = False


class CanvasTable(ReportModel):
    cells: list[list[TableCell]] = Field(min_length=1, max_length=20)
    widths: list[int] = Field(min_length=1, max_length=12)
    heights: list[int] = Field(min_length=1, max_length=20)
    header: bool = True
    striped: bool = True
    header_fill: str = Field("#406fc1", pattern=COLOR)
    stripe_fill: str = Field("#eff4fb", pattern=COLOR)

    @model_validator(mode="after")
    def grid(self):
        h,w=len(self.heights),len(self.widths)
        if len(self.cells)!=h or any(len(row)!=w for row in self.cells):
            raise ValueError("行列尺寸与表格不符")
        if any(k < 1 or k > 2000 for k in self.widths+self.heights):
            raise ValueError("行列宽高应在1至2000之间")
        covered=set()
        for r,row in enumerate(self.cells):
            for c,cell in enumerate(row):
                if cell.colspan==cell.rowspan==1:
                    continue
                area={(i,j) for i in range(r,r+cell.rowspan) for j in range(c,c+cell.colspan)}
                if r+cell.rowspan>h or c+cell.colspan>w or covered.intersection(area):
                    raise ValueError("合并单元格越界或重叠")
                covered.update(area)
        return self


class CanvasNode(ReportModel):
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")
    kind: Literal['text', 'shape', 'image', 'metric', 'chart','table']
    x: float = Field(ge=0, le=1280, allow_inf_nan=False)
    y: float = Field(ge=0, le=9050, allow_inf_nan=False)
    width: float = Field(ge=40, le=1280, allow_inf_nan=False)
    height: float = Field(ge=30, le=9050, allow_inf_nan=False)
    text: str = Field(default='', max_length=8000)
    binding: str = Field(default='unit_nav', pattern=BINDING)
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
    hidden: bool = False
    shape: Literal["rect","slant","triangle","trapezoid","line"] = "rect"
    table: CanvasTable | None = None
    line_height: float | None = Field(None, ge=1,le=3,allow_inf_nan=False)
    letter_spacing: int = Field(0,ge=0,le=30)
    line_width: int = Field(3,ge=1,le=16)
    tick_count: int | None = Field(None,ge=2,le=18)

    @model_validator(mode='after')
    def image_source(self):
        if (self.kind == 'table') != (self.table is not None):
            raise ValueError('仅表格元素须提供单元格')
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
    height: int = Field(1810, ge=1810, le=9050)
    paginate: bool = False
    background: str = Field(default='#ffffff', pattern=r'^#[0-9a-fA-F]{6}$')
    show_source_footer: bool = True
    nodes: list[CanvasNode] = Field(max_length=60)

    @model_validator(mode='after')
    def bounds(self):
        if len({n.id for n in self.nodes}) != len(self.nodes):
            raise ValueError('元素ID不能重复')
        if sum(len(n.src) for n in self.nodes) > 3000000:
            raise ValueError('画布图片总大小超过限制，请压缩图片')
        if self.paginate and self.height % 1810:
            raise ValueError("分页高度须为1810的整倍数")
        if sum(len(cell.text) for n in self.nodes if n.table for row in n.table.cells for cell in row)>120000:
            raise ValueError("表格文本内容过长")
        content_height = self.height - (110 if self.show_source_footer else 0)
        for node in self.nodes:
            if node.x + node.width > self.width + .01 or node.y + node.height > content_height + .01:
                raise ValueError('元素超出画布或覆盖底部来源说明')
        return self
