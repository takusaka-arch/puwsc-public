param([string]$State, [string]$Title)
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$form = New-Object Windows.Forms.Form
$form.Text = $Title
$form.ClientSize = New-Object Drawing.Size(320, 180)
$form.StartPosition = 'CenterScreen'
$button = New-Object Windows.Forms.Button
$button.Text = 'Fixture button'
$button.Name = 'FixtureButton'
$button.AccessibleName = 'Fixture button'
$button.SetBounds(60, 75, 145, 36)
$button.add_Click({ Add-Content -LiteralPath $State -Value 'button' })
$form.Controls.Add($button)
$menu = New-Object Windows.Forms.MenuStrip
$file = New-Object Windows.Forms.ToolStripMenuItem
$file.Text = 'Fixture File'
$file.Name = 'FixtureFile'
$leaf = New-Object Windows.Forms.ToolStripMenuItem
$leaf.Text = 'Fixture action'
$leaf.Name = 'FixtureAction'
$leaf.add_Click({ Add-Content -LiteralPath $State -Value 'menu' })
[void]$file.DropDownItems.Add($leaf)
[void]$menu.Items.Add($file)
$form.Controls.Add($menu)
$form.MainMenuStrip = $menu
$form.add_Shown({ $form.Activate() })
[void]$form.ShowDialog()
