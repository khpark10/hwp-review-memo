"""Deterministic test adapter. Never used by the production default configuration."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from reportlab.pdfgen import canvas
from app.pdf_output import select_font
from app.legacy import hwpx_doc

source,target=map(Path,sys.argv[1:])
texts=hwpx_doc.dump_with_tables(str(source)).splitlines() if source.suffix=='.hwpx' else ['가상 HWP 변환 문서','한글 문서를 검토합니다.']
c=canvas.Canvas(str(target),pagesize=(595,842))
c.setFont(select_font(),11)
for i,line in enumerate(texts): c.drawString(40,780-i*36,line)
c.save()
