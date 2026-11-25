import base64
from email.message import EmailMessage
from html.parser import HTMLParser

from sqlalchemy import select

from app.mail_classification import _external_image_url, _safe_email_css, safe_message_html
from app.mail_sync import ingest_message
from app.models import MailItem
from conftest import login
from test_mail_classification import mailbox

PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jL1sAAAAASUVORK5CYII=')


class Images(HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.images = []
        self.feed(source)

    def handle_starttag(self, tag, attrs):
        if tag == 'img':
            self.images.append(dict(attrs))


def image_mail():
    msg = EmailMessage()
    msg['Subject'] = '图片与正文完整性测试'
    msg['From'] = 'sender@example.invalid'
    msg.set_content('完整文本备用正文')
    msg.add_alternative('''<html><head><style>
      .visible{color:#203040}
      @media print {.visible{display:none}.footer{display:none}}
      @media screen and (max-width:600px) {.wide{width:100%}}
    </style></head><body><p class="visible">正文开始</p>
      <img src="cid:logo%40mail" alt="内嵌标识" width="80" onerror="bad()">
      <img src="relative-banner.png" alt="内嵌横幅">
      <img src="https://images.example.invalid/banner.png" alt="网络横幅" width="1200" height="180">
      <img src="cid:missing" alt="缺失图片">
      <p class="footer">正文最后一行</p></body></html>''', subtype='html')
    html = msg.get_payload()[1]
    html.add_related(PNG, maintype='image', subtype='png', cid='<logo@mail>', disposition='inline')
    html.add_related(PNG, maintype='image', subtype='png', cid='<banner@mail>', disposition='inline')
    html.get_payload()[2]['Content-Location'] = 'relative-banner.png'
    return msg


def test_inline_images_are_self_contained_and_external_images_are_explicit():
    msg = image_mail()
    info = {}
    output = safe_message_html(msg, image_info=info)
    images = Images(output).images
    assert len(images) == 2
    assert all(img['src'].startswith('data:image/png;base64,') for img in images)
    assert all('onerror' not in img for img in images)
    assert info == {'external_image_count': 1, 'unavailable_image_count': 1}
    assert '外部图片未加载：网络横幅' in output
    assert '内嵌图片不可用' in output
    assert 'images.example.invalid' not in output
    assert "img-src data:;" in output
    assert '正文最后一行' in output
    enabled = safe_message_html(msg, allow_external_images=True)
    assert len(Images(enabled).images) == 3
    assert 'https://images.example.invalid/banner.png' in enabled
    assert "img-src data: https:;" in enabled
    assert 'referrerpolicy="no-referrer"' in enabled


def test_media_conditions_are_preserved_and_never_leak_globally():
    css = _safe_email_css('''
      @import "https://bad.example.invalid/style.css";
      @media print { .one{display:none} .two{display:none} }
      .two{color:red}
      @supports(display:grid){.two{display:none}.three{display:none}}
      body .normal{background:url(https://bad.example.invalid/pixel);color:green}
    ''')
    assert '@media print{#xuchuan-mail-content .one{display: none}#xuchuan-mail-content .two{display: none}}' in css
    assert '#xuchuan-mail-content .two{color: red}' in css
    assert '.three' not in css
    assert 'bad.example.invalid' not in css
    assert '#xuchuan-mail-content .normal{color: green}' in css
    assert '</style>' not in _safe_email_css('p{font-family:"</style><script>bad</script>"}')
    long_css = _safe_email_css(".long{font-family:'" + "a" * 280 + "'}" + ("p{color:red}" * 3000))
    assert len(long_css) <= 20000 and long_css.count('{') == long_css.count('}')


def test_hidden_external_images_never_request_read_receipts():
    msg = EmailMessage()
    msg.set_content('完整正文')
    msg.add_alternative('''<img src="https://images.example.invalid/logo.png">
      <img src="https://count.example.invalid/beacon?uid=private" style="display:none">
      <img src="https://count.example.invalid/other" style="visibility: HIDDEN !important">
      <p>正文完整</p>''', subtype='html')
    for allowed in (False, True):
        info = {}
        output = safe_message_html(msg, allow_external_images=allowed, image_info=info)
        assert 'count.example.invalid' not in output and 'private' not in output
        assert info['external_image_count'] == 1
        assert len(Images(output).images) == int(allowed)
        assert '正文完整' in output


def test_untrusted_image_urls_and_oversized_inline_images_stay_inert():
    msg = EmailMessage()
    msg.set_content('fallback')
    msg.add_alternative('''<img src="javascript:bad()"><img src="file:///etc/passwd">
      <img src="https://127.0.0.1/image"><img src="https://localhost/image">
      <img src="https://host.internal/image"><img src="https://example.invalid:8443/image">
      <img src="https://user:password@example.invalid/image"><svg><script>bad()</script></svg>''', subtype='html')
    output = safe_message_html(msg, allow_external_images=True)
    assert not Images(output).images
    assert _external_image_url('http://images.example.invalid/legacy.png') == 'https://images.example.invalid/legacy.png'
    assert _external_image_url('http://127.0.0.1/image') is None
    assert 'password' not in output and 'javascript:' not in output and '<svg' not in output
    oversized = image_mail()
    related = oversized.get_payload()[1]
    related.add_related(b'x' * (4 * 1024 * 1024 + 1), maintype='image', subtype='png', cid='<large>', disposition='inline')
    # Overlarge content is not copied into the HTML even when it has a matching CID.
    html = related.get_payload()[0]
    html.set_content('<img src="cid:large" alt="超限图片">', subtype='html')
    assert not Images(safe_message_html(oversized)).images


def test_mail_api_keeps_image_opt_in_scoped_to_the_requested_message(env):
    app, client, ids = env
    with app.state.factory.begin() as db:
        box = mailbox(db, ids['a'])
        document_id = ingest_message(db, app.state.settings, box, '1', 'images', image_mail().as_bytes())
        item = db.scalar(select(MailItem).where(MailItem.document_id == document_id))
        item_id = item.id
    login(client)
    url = f'/api/mail-items/{item_id}'
    default = client.get(url)
    assert default.status_code == 200, default.text
    assert default.json()['external_image_count'] == 1
    assert len(Images(default.json()['body_html']).images) == 2
    allowed = client.get(url, params={'external_images': 'true'})
    assert allowed.status_code == 200, allowed.text
    assert len(Images(allowed.json()['body_html']).images) == 3
    # A fresh/default read still blocks outside resources and preserves the original.
    assert len(Images(client.get(url).json()['body_html']).images) == 2
    # The actual frame must have its own policy, rather than inheriting the
    # application's stricter img-src via srcdoc. Permissions remain identical.
    preview = client.get(url + '/body', params={'external_images': 'true'})
    assert preview.status_code == 200
    assert len(Images(preview.text).images) == 3
    assert "img-src data: https:;" in preview.headers['content-security-policy']
    assert "default-src 'none'" in preview.headers['content-security-policy']
    assert "frame-ancestors 'self'" in preview.headers['content-security-policy']
    assert preview.headers['x-frame-options'] == 'SAMEORIGIN'
    assert preview.headers['referrer-policy'] == 'no-referrer'
    assert preview.headers['cache-control'] == 'no-store'
    hidden = client.get(url + '/body')
    assert len(Images(hidden.text).images) == 2
    assert "img-src data:;" in hidden.headers['content-security-policy']
    assert "img-src 'self' data:;" in client.get('/').headers['content-security-policy']
    login(client, 'fund')
    assert client.get(url, params={'external_images': 'true'}).status_code == 403
    assert client.get(url + '/body', params={'external_images': 'true'}).status_code == 403
    client.post('/api/auth/logout')
    assert client.get(url + '/body', params={'external_images': 'true'}).status_code == 401
