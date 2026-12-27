#Requires -Version 7.7
<#
.SYNOPSIS
Build the offline handbook from the user guides in this checkout.
.EXAMPLE
pwsh -NoProfile -File .\tools\build_handbook.ps1
.EXAMPLE
pwsh -NoProfile -File .\tools\build_handbook.ps1 -Check
#>
[CmdletBinding()]
param([switch]$Check)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$root = Split-Path -Parent $PSScriptRoot
$output = Join-Path $root 'Start here.html'
$template = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'handbook_template.html') -Raw -Encoding utf8

# Only include the owner's guides. Do not walk into data or memory folders.
$chapters = [ordered]@{
    'README.md' = @('guide', 'Start here', 'Playing')
    'docs/android.md' = @('android', 'Record on Android', 'Playing')
    'docs/windows-usb.md' = @('usb', 'First USB test', 'Windows')
    'docs/portable.md' = @('portable', 'Portable app', 'Windows')
    'docs/offline-windows.md' = @('windows', 'Install and restore', 'Windows')
    'docs/parts.md' = @('parts', 'Parts and power', 'Wireless')
    'docs/pi.md' = @('pi', 'Set up the Pi', 'Wireless')
    'docs/offline-pi.md' = @('pi-kit', 'Install the Pi kit', 'Wireless')
    'docs/away.md' = @('away', 'Play away from home', 'Wireless')
    'hardware/README.md' = @('tray', 'Build the tray', 'Wireless')
    'deploy/indicator/README.md' = @('indicator', 'Status light', 'Wireless')
    'docs/offline-controls.md' = @('controls', 'Clock and shutdown', 'Wireless')
    'docs/research.md' = @('research', 'Options and recovery', 'Reference')
    'docs/verification.md' = @('verification', 'Verification', 'Reference')
    'dgtledger/data/openings.md' = @('openings', 'Opening names', 'Reference')
    'PRIVACY.md' = @('privacy', 'Your data', 'Reference')
    'SECURITY.md' = @('security', 'Report a problem', 'Reference')
    'docs/credits.md' = @('credits', 'Credits', 'Reference')
    'CONTRIBUTING.md' = @('contribute', 'Contributing', 'Development')
    'android/README.md' = @('build', 'Build Android', 'Development')
}
foreach ($file in Get-ChildItem -LiteralPath (Join-Path $root 'docs') -File -Filter '*.md') {
    if (-not $chapters.Contains("docs/$($file.Name)")) { throw "Add a chapter label for $($file.Name)." }
}
$jumpLinks = [ordered]@{
    'guide-start-on-this-pc' = 'Start on this PC'
    'guide-recording-at-the-board' = 'Record at the board'
    'guide-after-play' = 'Analyse a game'
    'guide-make-the-connection-wireless' = 'Go wireless'
    'guide-data-and-recovery' = 'Back up and restore'
}

function Get-HandbookPath([string]$Source, [string]$Reference) {
    if (-not $Reference) { return $Source }
    $path = [Uri]::UnescapeDataString($Reference)
    if ([IO.Path]::IsPathRooted($path)) { throw "Use a relative path in $Source." }
    $base = [IO.Path]::GetDirectoryName((Join-Path $root $Source))
    $absolute = [IO.Path]::GetFullPath($path, $base)
    $relative = [IO.Path]::GetRelativePath($root, $absolute).Replace('\', '/')
    if ($relative.StartsWith('../') -or -not (Test-Path -LiteralPath $absolute -PathType Leaf)) {
        throw "Missing or nonlocal resource in $Source ($Reference)."
    }
    return $relative
}

function ConvertTo-HandbookChapter([string]$Source, [string]$Key) {
    # Markdig's output for these guides is XML-compatible. Work on the
    # elements, never the contents of a shell command block.
    $markdown = [IO.File]::ReadAllText((Join-Path $root $Source)).ReplaceLineEndings("`n")
    $raw = (ConvertFrom-Markdown -InputObject $markdown).Html
    $article = [Xml.Linq.XElement]::Parse("<article>$raw</article>", [Xml.Linq.LoadOptions]::PreserveWhitespace)
    $article.SetAttributeValue('id', $Key)
    foreach ($heading in $article.Descendants() | Where-Object { $_.Name.LocalName -match '^h[2-6]$' }) {
        $slug = $heading.Attribute('id').Value
        # Markdig drops a leading number. Preserve anchors in the Pi setup guide.
        if ($heading.Value -match '^([0-9]+)\.\s') { $slug = "$($Matches[1])-$slug" }
        $heading.SetAttributeValue('id', "$Key-$slug")
    }
    $article.SetAttributeValue('aria-labelledby', $article.Element('h2').Attribute('id').Value)
    foreach ($a in @($article.Descendants('a'))) {
        $href = $a.Attribute('href').Value
        if ($href -match '^https?://') {
            $a.SetAttributeValue('rel', 'noreferrer')
            continue
        }
        $ref = $href.Split('#', 2)
        $path = Get-HandbookPath $Source $ref[0]
        if ($path -like '*.cmd') {
            # Browsers should never launch an executable from the handbook.
            $label = [IO.Path]::GetFileName($path)
            $name = [Xml.Linq.XElement]::new('code', $label)
            if ($a.Value -ne $label) { $a.AddBeforeSelf("$($a.Value) ") }
            $a.ReplaceWith($name)
            continue
        }
        if ($path -like '*.md') {
            if (-not $chapters.Contains($path)) { throw "Unlisted Markdown link from $Source to $path." }
            $destination = '#' + $chapters[$path][0]
            if ($ref.Length -eq 2) { $destination += '-' + $ref[1] }
        } else {
            $destination = $path.Replace(' ', '%20')
            if ($ref.Length -eq 2) { $destination += '#' + $ref[1] }
        }
        $a.SetAttributeValue('href', $destination)
    }
    foreach ($name in $article.Descendants() | Where-Object { $_.Name.LocalName -in 'code','strong' }) {
        if (-not $name.HasElements -and $name.Value -match '^[\w -]+\.cmd$') {
            $name.Name = 'code'
            $name.SetAttributeValue('class', 'filename')
        }
    }
    foreach ($block in $article.Descendants('pre')) { $block.SetAttributeValue('tabindex', '0') }
    foreach ($img in $article.Descendants('img')) {
        $path = Get-HandbookPath $Source $img.Attribute('src').Value
        $img.SetAttributeValue('src', $path.Replace(' ', '%20'))
        if ($path -eq 'hardware/tray.svg') {
            $caption = [Xml.Linq.XElement]::new('p', 'Preview only. Use the PDF at actual size for cutting.')
            $caption.SetAttributeValue('class', 'caption')
            $img.Parent.AddAfterSelf($caption)
        }
    }
    if ($Key -eq 'guide') {
        # A new installation creates the data folder on its first launch.
        $start = $article.Elements('h3') | Where-Object { $_.Attribute('id').Value -eq 'guide-start-on-this-pc' }
        $start.AddAfterSelf([Xml.Linq.XElement]::Parse(@'
<p class="setup"><strong>Using a new copy?</strong> Follow the instructions for your <a href="#portable-first-use">portable kit</a> or <a href="#windows-install-in-a-fresh-folder">offline installer</a>. If you have a backup, <a href="#windows-restore-your-games">restore your games</a> before opening the app.</p>
'@))
    }
    foreach ($table in @($article.Descendants('table'))) {
        $headers = @($table.Descendants('th'))
        $wrapper = [Xml.Linq.XElement]::new([Xml.Linq.XName]::Get('div'))
        $wrapper.SetAttributeValue('class', 'table-wrap')
        $wrapper.SetAttributeValue('role', 'region')
        $wrapper.SetAttributeValue('aria-label', ($headers.Value -join ', '))
        foreach ($header in $headers) { $header.SetAttributeValue('scope', 'col') }
        if ($headers.Count -gt 2) {
            # Give narrow screens the same labels in a single-column layout.
            $wrapper.SetAttributeValue('class', 'table-wrap stacked')
            foreach ($row in $table.Element('tbody').Elements('tr')) {
                $column = 0
                foreach ($cell in $row.Elements('td')) {
                    $field = [Xml.Linq.XElement]::new('span', $headers[$column++].Value)
                    $field.SetAttributeValue('aria-hidden', 'true')
                    $field.SetAttributeValue('class', 'field')
                    $cell.AddFirst($field)
                }
            }
        }
        $table.ReplaceWith($wrapper)
        $wrapper.Add($table)
    }
    return $article.ToString([Xml.Linq.SaveOptions]::DisableFormatting)
}

$index = [Collections.Generic.List[string]]::new()
$articles = [Collections.Generic.List[string]]::new()
$group = ''
foreach ($source in $chapters.Keys) {
    $key, $label, $category = $chapters[$source]
    if ($category -ne $group) {
        $group = $category
        $index.Add("<p>$group</p>")
    }
    if ($key -eq 'guide') {
        foreach ($jump in $jumpLinks.Keys) { $index.Add("<a href=`"#$jump`">$($jumpLinks[$jump])</a>") }
    } else {
        $index.Add("<a href=`"#$key`">$label</a>")
    }
    $articles.Add((ConvertTo-HandbookChapter $source $key))
}
$icon = [IO.File]::ReadAllText((Join-Path $root 'dgtledger/web/icon.svg')).Trim()
$icon = $icon.Replace('<svg ', '<svg aria-hidden="true" focusable="false" ')
$html = $template.Replace('<!--ICON-->', $icon).Replace('<!--INDEX-->', ($index -join "`n"))
$html = $html.Replace('<!--CHAPTERS-->', ($articles -join "`n")).TrimEnd().ReplaceLineEndings("`n") + "`n"

$ids = [Collections.Generic.HashSet[string]]::new([StringComparer]::Ordinal)
foreach ($match in [regex]::Matches($html, '\sid="([^"]+)"')) {
    if (-not $ids.Add($match.Groups[1].Value)) { throw "Duplicate handbook ID $($match.Value)." }
}
foreach ($match in [regex]::Matches($html, '\shref="#([^"]+)"')) {
    if (-not $ids.Contains($match.Groups[1].Value)) { throw "Missing handbook section $($match.Value)." }
}
if ($Check) {
    if (-not (Test-Path -LiteralPath $output) -or [IO.File]::ReadAllText($output).ReplaceLineEndings("`n") -cne $html) {
        throw 'Start here.html needs to be rebuilt. Run tools/build_handbook.ps1 from PowerShell 7.7.'
    }
} else {
    [IO.File]::WriteAllText($output, $html, [Text.UTF8Encoding]::new($false))
}
Write-Output "Start here.html verified with $($articles.Count) chapters."
