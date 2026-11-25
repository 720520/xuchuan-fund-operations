"""Read labeled CITICS confirmation cells, never adjacent balances or NAV estimates."""
import re
import subprocess
from xml.etree import ElementTree

VERSION = 'confirmation-v2'


def explicit_class(value):
    """Only an explicitly printed class token, never a fee mode or product name."""
    match = re.fullmatch(r'([A-Z])(?:类(?:份额)?)?', value or '')
    return match[1] + '类' if match else None


def short_name_class(value):
    # CITICS prints e.g. 吉余天乙1号A. Requiring the Chinese name boundary
    # avoids treating the final letter of an English product name as a class.
    match = re.search(r'[\u4e00-\u9fff0-9]([A-Z])(?:类(?:份额)?)?$', value or '')
    return match[1] + '类' if match else None


def parse_pdf_confirmation(content):
    # Poppler handles the UniGB-UTF16 fonts used by these signed originals. pypdf
    # currently decodes them incorrectly and its layout mode omits Form XObjects.
    # Pipe bytes, not user-controlled paths; keep originals and signatures intact.
    try:
        result = subprocess.run(
            ['pdftotext', '-bbox-layout', '-enc', 'UTF-8', '-', '-'],
            input=content, capture_output=True, timeout=20, check=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError('confirmation_pdf_extraction_unavailable') from exc
    if len(result.stdout) > 8_000_000:
        raise ValueError('confirmation_pdf_too_large')
    root = ElementTree.fromstring(result.stdout)
    ns = '{http://www.w3.org/1999/xhtml}'
    records = []
    for page in root.iter(ns + 'page'):
        words = [(word.text or '', float(word.get('xMin')), float(word.get('yMin')),
                  float(word.get('xMax'))) for word in page.iter(ns + 'word')]
        text = ''.join(word[0] for word in words)
        if '基金交易确认函' not in text or 'CITICS' not in text:
            raise ValueError('unsupported_confirmation_pdf_template')

        def label(name):
            found = [word for word in words if word[0] == name]
            if len(found) != 1:
                raise ValueError('ambiguous_confirmation_pdf_label')
            return found[0]

        # The template has three columns, with a bilingual label followed by its
        # value. Anchor to printed labels so page scaling does not change cells.
        columns = [label(name)[1] for name in ('申请份额', '确认份额', '份额余额')]
        columns.append(float(page.get('width')) * .955)
        scale = float(page.get('width')) / 595.32
        if not all(140 * scale < b - a < 210 * scale for a, b in zip(columns, columns[1:])):
            raise ValueError('unsupported_confirmation_pdf_layout')

        def value(name):
            _, x, y, _ = label(name)
            column = min(range(3), key=lambda i: abs(columns[i] - x))
            if abs(columns[column] - x) > 5 * scale:
                raise ValueError('unsupported_confirmation_pdf_layout')
            left, right = columns[column:column + 2]
            left += (right - left) * .51
            cells = [word for word in words if left <= word[1] < right
                     and word[3] <= right + scale and y - 4 * scale <= word[2] < y + 18 * scale]
            cells.sort(key=lambda word: (round(word[2] / (3 * scale)), word[1]))
            return ''.join(word[0] for word in cells).strip()

        if value('确认状态') != '确认成功':
            raise ValueError('unsuccessful_confirmation')
        record = {key: value(name) for name, key in (
            ('基金代码', 'product_code'), ('投资人名称', 'investor_name'),
            ('份额类别', 'share_name'), ('确认日期', 'confirmation_date'),
            ('业务类型', 'business_type'), ('确认份额', 'units'),
            ('确认金额(元)', 'amount'), ('TA确认号', 'business_ref'),
        )}
        if not all(record.values()):
            raise ValueError('incomplete_confirmation_pdf')
        record['custodian_product_code'] = record['product_code']
        if any(word[0] == '协会基金代码' for word in words):
            association_code = value('协会基金代码')
            if not re.fullmatch(r'[A-Z0-9]{6}', association_code):
                raise ValueError('invalid_confirmation_association_code')
            record.update(product_code=association_code, product_code_source='association_code')
        record['share_balance'] = value('份额余额')
        if any(word[0] == '基金简称' for word in words):
            record['fund_short_name'] = value('基金简称')
        record['raw_share_name'] = record['share_name']
        printed_class = explicit_class(record['share_name'])
        short_class = short_name_class(record.get('fund_short_name'))
        if printed_class and short_class and printed_class != short_class:
            raise ValueError('conflicting_confirmation_share_class')
        if record['share_name'] in {'前收费', '后收费', '不收费'}:
            record['fee_mode'] = record['share_name']
            if short_class:
                record.update(share_name=short_class, share_scope='class', share_class_source='fund_short_name')
            else:
                record.update(share_name='总份额', share_scope='fund')
        elif printed_class:
            record.update(share_name=printed_class, share_class_source='share_name')
        elif short_class:
            raise ValueError('conflicting_confirmation_share_class')
        records.append(record)
    return records
