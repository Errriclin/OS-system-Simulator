param([string]$Workspace = (Split-Path $PSScriptRoot -Parent))
$ErrorActionPreference = 'Stop'
$qaRoot = Join-Path $Workspace 'tmp/report_qa'
$word = $null
$openedDocument = $null
try {
    $word = New-Object -ComObject Word.Application
    $word.Visible = $false
    $word.DisplayAlerts = 0
    foreach ($entry in @(@('课程设计报告','report'), @('主干源码','source'))) {
        $docxPath = Join-Path $Workspace ('output/' + $entry[0] + '.docx')
        $renderPath = Join-Path $qaRoot $entry[1]
        [void](New-Item -ItemType Directory -Force -Path $renderPath)
        $pdfPath = Join-Path $renderPath ($entry[1] + '.pdf')
        $openedDocument = $word.Documents.Open($docxPath, $false, $true)
        $openedDocument.Repaginate()
        $pages = $openedDocument.ComputeStatistics(2)
        $openedDocument.ExportAsFixedFormat($pdfPath, 17)
        $openedDocument.Close(0)
        [void][Runtime.InteropServices.Marshal]::ReleaseComObject($openedDocument)
        $openedDocument = $null
        Write-Output ($entry[1] + ': ' + $pages + ' pages; ' + $pdfPath)
    }
}
finally {
    if ($null -ne $openedDocument) { $openedDocument.Close(0) }
    if ($null -ne $word) {
        $word.Quit()
        [void][Runtime.InteropServices.Marshal]::ReleaseComObject($word)
    }
}
