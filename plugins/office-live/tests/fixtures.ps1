# Opens Word, Excel and PowerPoint in the current desktop session with unsaved documents
# whose content tests/test_integration.py asserts on. Run it in the interactive session.
# ASCII only: Windows PowerShell 5.1 reads a script without a BOM in the ANSI code page.
$ErrorActionPreference = 'Stop'
$hangul = -join ([char]0xD55C, [char]0xAE00) # "hangul" in Hangul

$word = New-Object -ComObject Word.Application
$word.Visible = $true
$doc = $word.Documents.Add()
$lines = @(
    @('Alpha', -2), @('First body paragraph.', -1),
    @("Beta $hangul", -3), @('Second body paragraph.', -1),
    @('Gamma', -2)
)
$sel = $word.Selection
foreach ($line in $lines) {
    $sel.Style = $line[1] # wdStyleHeading1 = -2, wdStyleHeading2 = -3, wdStyleNormal = -1
    $sel.TypeText($line[0])
    $sel.TypeParagraph()
}
$sel.Style = -1
$sel.TypeText((1..300 | ForEach-Object { "Line $_" }) -join "`r")
$sel.TypeParagraph()
$table = $doc.Tables.Add($sel.Range, 2, 2)
$table.Cell(1, 1).Range.Text = 'A1'
$table.Cell(1, 2).Range.Text = 'B1'
$table.Cell(2, 1).Range.Text = 'A2'
$table.Cell(2, 2).Range.Text = 'B2'
$doc.Paragraphs.Item(2).Range.Select()

$excel = New-Object -ComObject Excel.Application
$excel.Visible = $true
$excel.UserControl = $true
$book = $excel.Workbooks.Add()
$sheet = $book.Worksheets.Item(1)
$sheet.Name = 'Data'
$sheet.Range('A1:C1').Value2 = [object[]]('Item', 'Qty', 'Double')
$sheet.Range('A2').Value2 = 'Widget'
$sheet.Range('B2').Value2 = 21
$sheet.Range('C2').Formula = '=B2*2'
$sheet.Range('A3').Value2 = $hangul
$sheet.Range('B3').Formula = '=1/0'
$sheet.Range('C3').Formula = '=DATE(2026,12,10)'
$sheet.Range('C3').NumberFormat = 'yyyy-mm-dd'
$sheet.Range('A4').Value2 = $true
[void]$book.Worksheets.Add([Type]::Missing, $sheet)
$book.Worksheets.Item(2).Name = 'Empty'
$sheet.Activate()
$sheet.Range('B2:C2').Select()

$ppt = New-Object -ComObject PowerPoint.Application
$ppt.Visible = -1
$deck = $ppt.Presentations.Add()
$s1 = $deck.Slides.Add(1, 1) # ppLayoutTitle
$s1.Shapes.Item(1).TextFrame.TextRange.Text = 'Deck title'
$s1.Shapes.Item(2).TextFrame.TextRange.Text = 'Subtitle text'
$s2 = $deck.Slides.Add(2, 2) # ppLayoutText
$s2.Shapes.Item(1).TextFrame.TextRange.Text = 'Second'
$s2.Shapes.Item(2).TextFrame.TextRange.Text = "Bullet one`rBullet $hangul"
$s2.NotesPage.Shapes.Placeholders.Item(2).TextFrame.TextRange.Text = 'Speaker note'
$ppt.ActiveWindow.View.GotoSlide(2)

'fixtures ready'
