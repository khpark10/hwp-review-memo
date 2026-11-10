"""Preserve nested table structure from LibreOffice's HWP import sidecar."""
from pathlib import Path
import zipfile
from lxml import etree

from .models import ReviewDocument

T='{urn:oasis:names:tc:opendocument:xmlns:table:1.0}'
X='{urn:oasis:names:tc:opendocument:xmlns:text:1.0}'


def text_of(node):
    if node.tag==T+'table': return ''
    if node.tag==X+'s': return ' '*min(100,int(node.get(X+'c','1')))
    if node.tag==X+'tab': return ' ⇥ '
    if node.tag==X+'line-break': return ' ⏎ '
    return (node.text or '')+''.join(text_of(child)+(child.tail or '') for child in node)


def paragraphs(container):
    result=[]
    for child in container:
        if child.tag in (X+'p',X+'h'): result.append(text_of(child))
        elif child.tag!=T+'table': result.extend(paragraphs(child))
    return result


def rows(table):
    for child in table:
        if child.tag==T+'table-row': yield child
        elif child.tag in (T+'table-header-rows',T+'table-rows',T+'table-row-group'): yield from rows(child)


def extract_odt(path: Path):
    with zipfile.ZipFile(path) as archive:
        if sum(i.file_size for i in archive.infolist())>256*1024**2: raise ValueError('ODT 크기 제한')
        data=archive.read('content.xml')
    if b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper(): raise ValueError('ODT XML 외부 엔티티')
    root=etree.fromstring(data,etree.XMLParser(resolve_entities=False,no_network=True))
    tables=list(root.iter(T+'table'))
    table_ids={element:f'o.t{i}' for i,element in enumerate(tables)}
    cell_ids={};models=[];by_element={}
    for table in tables:
        cells=[];row_index=0
        for row in rows(table):
            repeat=int(row.get(T+'number-rows-repeated','1'))
            if repeat>2000: raise ValueError('ODT 반복 행 제한')
            for _ in range(repeat):
                col=0
                for cell in row:
                    if cell.tag not in (T+'table-cell',T+'covered-table-cell'): continue
                    repeated=int(cell.get(T+'number-columns-repeated','1'))
                    if repeated>200: raise ValueError('ODT 반복 열 제한')
                    for _ in range(repeated):
                        if cell.tag==T+'table-cell':
                            cid=f'{table_ids[table]}.r{row_index}.c{col}'
                            cell_ids.setdefault(cell,cid)
                            cells.append({'id':cid,'row':row_index,'col':col,
                                'row_span':int(cell.get(T+'number-rows-spanned','1')),
                                'col_span':int(cell.get(T+'number-columns-spanned','1')),
                                'text':' ⏎ '.join(paragraphs(cell))})
                        col+=1
                row_index+=1
        parent=table.getparent()
        while parent is not None and parent.tag!=T+'table-cell': parent=parent.getparent()
        parent_table=parent.getparent() if parent is not None else None
        while parent_table is not None and parent_table.tag!=T+'table': parent_table=parent_table.getparent()
        context=[];sibling=table.getprevious()
        for _ in range(3):
            if sibling is None: break
            if sibling.tag in (X+'p',X+'h'): context.append(text_of(sibling))
            sibling=sibling.getprevious()
        model={'id':table_ids[table],'cells':cells,'parent_table_id':table_ids.get(parent_table),
               'parent_cell_id':cell_ids.get(parent),'context':'\n'.join(context),'source':'hwp-odt'}
        models.append(model);by_element[table]=model
    lines=[]
    def dump(container):
        for element in container:
            if element.tag in (X+'p',X+'h'):
                value=text_of(element)
                if value.strip(): lines.append(value)
            elif element.tag==T+'table':
                model=by_element[element]
                grouped={}
                for c in model['cells']: grouped.setdefault(c['row'],[]).append(c)
                width=max((c['col']+c['col_span'] for c in model['cells']),default=1)
                lines.append(f'┌표 {len(grouped)}행x{width}열')
                for row in grouped.values():
                    values=['']*width
                    for cell in row: values[cell['col']]=cell['text']
                    lines.append('│ '+' | '.join(values))
                lines.append('└')
                for child in element.iter(T+'table'):
                    if child is element: continue
                    ancestor=child.getparent()
                    while ancestor is not None and ancestor.tag!=T+'table': ancestor=ancestor.getparent()
                    if ancestor is element:
                        dump_child(child)
            else: dump(element)
    def dump_child(table):
        model=by_element[table]
        lines.append(f'┌표 {len({c["row"] for c in model["cells"]})}행x{max((c["col"]+1 for c in model["cells"]),default=1)}열')
        for r in sorted({c['row'] for c in model['cells']}): lines.append('│ '+' | '.join(c['text'] for c in model['cells'] if c['row']==r))
        lines.append('└')
        for child in table.iter(T+'table'):
            if child is table: continue
            ancestor=child.getparent()
            while ancestor is not None and ancestor.tag!=T+'table': ancestor=ancestor.getparent()
            if ancestor is table: dump_child(child)
    dump(root)
    return ReviewDocument(lines,'hwp-odt',tables=models)
