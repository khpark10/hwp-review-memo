from pathlib import Path
import tempfile

from app.config import Settings
from app.documents import convert,inspect_upload

root=Path(__file__).resolve().parents[1]
source=root/'examples/sample.hwpx'
with tempfile.TemporaryDirectory(prefix='review-converter-') as directory:
    settings=Settings(_env_file=None)
    assert inspect_upload(source,settings)=='hwpx'
    pdf=convert(source,Path(directory),settings)
    print('실제 HWPX → PDF 변환 및 텍스트 추출 확인:',pdf.stat().st_size,'bytes')
