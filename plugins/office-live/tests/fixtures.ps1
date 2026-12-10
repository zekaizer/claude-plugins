# Opens Word, Excel and PowerPoint in the current desktop session with unsaved documents
# whose content tests/test_integration.py asserts on. Run it in the interactive session.
# Each app gets two documents: a "rich" one holding one of every element the readers handle,
# then a plain one, created last so that it is the active document.
# ASCII only: Windows PowerShell 5.1 reads a script without a BOM in the ANSI code page.
$ErrorActionPreference = 'Stop'
$hangul = -join ([char]0xD55C, [char]0xAE00) # "hangul" in Hangul

Add-Type -AssemblyName System.Drawing
$picture = Join-Path $env:TEMP 'office-live-fixture.png'
$bitmap = New-Object Drawing.Bitmap 200, 120
$graphics = [Drawing.Graphics]::FromImage($bitmap)
$graphics.Clear([Drawing.Color]::SteelBlue)
$graphics.Dispose()
$bitmap.Save($picture, [Drawing.Imaging.ImageFormat]::Png)
$bitmap.Dispose()

$word = New-Object -ComObject Word.Application
$word.Visible = $true

$rich = $word.Documents.Add()
$rich.Content.InsertAfter("Part One`rIntro paragraph with deleted WORD here.`rFirst item`rSecond item`rSentence with footnote.`rLink here.`rDetail`ra^2+b^2=c^2`rPart Two`rBefore table`r")
$rich.Paragraphs.Item(1).Style = -2
$rich.Paragraphs.Item(7).Style = -3
$rich.Paragraphs.Item(9).Style = -2
$rich.Range($rich.Paragraphs.Item(3).Range.Start, $rich.Paragraphs.Item(4).Range.End).ListFormat.ApplyNumberDefault()
$r = $rich.Paragraphs.Item(5).Range
$rich.Footnotes.Add($rich.Range($r.End - 1, $r.End - 1)).Range.Text = 'Footnote body'
$r = $rich.Paragraphs.Item(6).Range
[void]$r.Find.Execute('Link')
[void]$rich.Hyperlinks.Add($r, 'https://example.com/x')
$r = $rich.Paragraphs.Item(8).Range
[void]$r.MoveEnd(1, -1) # wdCharacter: leave the paragraph mark out of the equation
[void]$rich.OMaths.Add($r)
$rich.OMaths.Item(1).BuildUp()
# A regular grid whose rows start and end with empty cells.
$r = $rich.Content
$r.Collapse(0)
$grid = $rich.Tables.Add($r, 2, 3)
$grid.Cell(1, 2).Range.Text = 'b'
$grid.Cell(1, 3).Range.Text = 'c'
$grid.Cell(2, 1).Range.Text = 'd'
$rich.Content.InsertAfter("Between tables`r")
# Merged cells: (1,1)+(1,2) across, (2,3)+(3,3) down.
$r = $rich.Content
$r.Collapse(0)
$merged = $rich.Tables.Add($r, 3, 3)
foreach ($i in 1..3) { foreach ($j in 1..3) { $merged.Cell($i, $j).Range.Text = "r${i}c$j" } }
$merged.Cell(1, 1).Merge($merged.Cell(1, 2))
$merged.Cell(2, 3).Merge($merged.Cell(3, 3))
$rich.Content.InsertAfter("After table.`r")
$r = $rich.Content
$r.Collapse(0)
$rich.InlineShapes.AddPicture($picture, $false, $true, $r).AlternativeText = 'Architecture diagram alt'
$rich.Shapes.AddTextbox(1, 100, 600, 200, 40).TextFrame.TextRange.Text = 'Text box content'
$rich.Sections.Item(1).Headers.Item(1).Range.Text = 'Header text'
[void]$rich.Comments.Add($rich.Paragraphs.Item(5).Range, 'Comment body')
$rich.TrackRevisions = $true
$r = $rich.Paragraphs.Item(2).Range
[void]$r.Find.Execute('WORD ')
[void]$r.Delete()
$r = $rich.Paragraphs.Item(2).Range
[void]$r.Find.Execute('here')
$r.InsertBefore('ADDED ')
$rich.TrackRevisions = $false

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

$rich = $excel.Workbooks.Add()
$report = $rich.Worksheets.Item(1)
$report.Name = 'Report'
$report.Range('A1:D1').Value2 = [object[]]('Name', 'Share', 'Date', 'Amount')
$people = @(@('Alice', 0.153, 1234.5), @('Bob', 0.25, 80), @('Carol', 0.1, 250), @('Dave', 0.4, 99.99))
foreach ($i in 0..3) {
    $row = $i + 2
    $report.Range("A${row}:D$row").Value2 = [object[]]($people[$i][0], $people[$i][1], $null, $people[$i][2])
    $report.Range("C$row").Formula = "=DATE(2026,12,$($i + 1))"
}
$report.Range('B2:B5').NumberFormat = '0.0%'
$report.Range('C2:C5').NumberFormat = 'yyyy-mm-dd'
$report.Range('D2:D5').NumberFormat = '$#,##0.00'
[void]$report.Columns.AutoFit()
$report.Range('F1:G2').Merge()
$report.Range('F1').Value2 = 'Merged'
[void]$report.Range('A2').AddComment('Legacy note')
[void]$report.Range('A3').AddCommentThreaded('Threaded comment')
$chart = $report.ChartObjects().Add(350, 120, 300, 200).Chart
$chart.SetSourceData($report.Range('A1:B5'))
$chart.ChartType = 51 # xlColumnClustered
$chart.HasTitle = $true
$chart.ChartTitle.Text = 'Share by name'
$report.Shapes.AddPicture($picture, $false, $true, 20, 200, 100, 60).AlternativeText = 'Sheet picture alt'
[void]$report.Range('A1:D5').AutoFilter(1, '<>Carol')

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

$rich = $ppt.Presentations.Add()
$r1 = $rich.Slides.Add(1, 2) # ppLayoutText
$r1.Shapes.Item(1).TextFrame.TextRange.Text = 'Rich title'
$body = $r1.Shapes.Item(2).TextFrame.TextRange
$body.Text = "Top A`rChild A1`rTop B"
$body.Paragraphs(2).IndentLevel = 2
$r1.Shapes.AddPicture($picture, 0, -1, 500, 300, 100, 60).AlternativeText = 'Slide picture alt'
[void]$r1.Comments.Add(10, 10, 'Tester', 'TT', 'Comment text')
$r2 = $rich.Slides.Add(2, 12) # ppLayoutBlank
$a = $r2.Shapes.AddShape(1, 50, 50, 120, 60)
$a.TextFrame.TextRange.Text = 'Box A'
$b = $r2.Shapes.AddShape(1, 350, 50, 120, 60)
$b.TextFrame.TextRange.Text = 'Box B'
$link = $r2.Shapes.AddConnector(1, 0, 0, 10, 10)
$link.ConnectorFormat.BeginConnect($a, 4)
$link.ConnectorFormat.EndConnect($b, 2)
$nodes = $r2.Shapes.AddSmartArt($ppt.SmartArtLayouts.Item(1), 50, 200, 400, 200).SmartArt.AllNodes
foreach ($i in 1..$nodes.Count) { $nodes.Item($i).TextFrame2.TextRange.Text = "Node $i" }
[void]$rich.SectionProperties.AddBeforeSlide(1, 'Intro')
[void]$rich.SectionProperties.AddBeforeSlide(2, 'Body')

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
