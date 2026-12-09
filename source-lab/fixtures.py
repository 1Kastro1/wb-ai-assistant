"""Entirely fictional products and manufacturer pages. No real instructions."""
from extraction import PageIdentity

IDENTITY=PageIdentity('https://manufacturer.example/cleaner/ax-123','EXAMPLEBRAND','AX-123')
HEADING='<h1>EXAMPLEBRAND Cleaner AX-123</h1>'
BODY='<p>Артикул производителя: AX-123</p><p>Описание вымышленного учебного очистителя. Этот текст создан только для испытания программы извлечения информации и не является инструкцией настоящего товара.</p><h2>Порядок применения</h2><p>Нанесите состав на учебную пластину. Выдержка 30 секунд.</p><p>Не смешивать с другим составом. Не применять на нагретой поверхности.</p><table><tr><th>Объём</th><td>250 мл</td></tr><tr><th>Температура</th><td>20 °C</td></tr></table><p>После выполнения учебного опыта удалите остатки материала. Храните демонстрационную пластину отдельно от других материалов.</p>'
NOISE='<aside class="related-products"><p>Соседний товар AX-999: 900 мл. Не читать как инструкцию текущего товара.</p></aside><div class="reviews"><p>Отзыв: держите 999 секунд.</p></div><div hidden><p>Скрытый текст: 777 мл.</p></div><script>external secret script marker</script>'


def page(body=BODY,heading=HEADING,extra=NOISE):
    return ('<!doctype html><html lang="ru"><body><nav>Каталог и меню</nav><main>'+heading+body+extra+'</main><footer>Реклама и доставка</footer></body></html>').encode('utf-8')


CASES=[
    ('correct-product',page(),IDENTITY.url,True),
    ('clean-product',page(extra=''),IDENTITY.url,True),
    ('wrong-page',page(), 'https://other.example/cleaner/ax-123',False),
    ('wrong-article',page(body=BODY.replace('AX-123','AX-124')),IDENTITY.url,False),
    ('mixed-articles',page(body=BODY+'<p>Артикул производителя: AX-999</p>'),IDENTITY.url,False),
    ('wrong-title',page(heading=HEADING.replace('AX-123','AX-124')),IDENTITY.url,False),
    ('article-prefix',page(heading=HEADING.replace('AX-123','AX-1234')),IDENTITY.url,False),
    ('missing-article',page(body=BODY.replace('<p>Артикул производителя: AX-123</p>','')),IDENTITY.url,False),
    ('multiple-headings',page(heading=HEADING+HEADING),IDENTITY.url,False),
    ('oversize',b'x'*(512*1024+1),IDENTITY.url,False),
]
REQUIRED=['Выдержка 30 секунд.', 'Не смешивать с другим составом.', '250 мл', '20 °C']
FORBIDDEN=['AX-999','999 секунд','777 мл','secret script marker','Реклама и доставка']
