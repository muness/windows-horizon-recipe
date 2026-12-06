# Display sizing and keyboard shortcuts in nested Horizon

The Linux compositor sizes the Remmina window. Remmina displays the local Windows VM’s framebuffer. Horizon Client inside that VM displays the remote Windows desktop. A resize or shortcut can reach one layer and stop there.

## Match the pixels on an ultrawide

1. Find the monitor’s physical mode and compositor scale. On Hyprland use `hyprctl monitors -j | jq '.[] | {id, name, width, height, scale, transform}'`. Find the Remmina window with `hyprctl clients -j | jq '.[] | select(.class == "org.remmina.Remmina") | {title, monitor, size, fullscreen}'`. Hyprland reports the window size in logical units. If tabs, scrollbars or a toolbar take up space, measure the inner VNC viewport instead.
2. Choose the guest resolution for the area you want to fill. For a native Wayland window, **physical viewport size ≈ logical viewport size × monitor scale** on each axis. On the reference ultrawide the fullscreen panel was **3840×1600**. The windowed viewport was **2856×1143** at **4/3** scale, giving **3808×1524** physical pixels. Fitting the fullscreen resolution into that window with stretching enabled made the picture about 4% wider.
3. Apply the windowed resolution with `./recipe resize --size 3808x1524`, substituting your own measurements. This changes the running VM. The tray’s **Fit to window** uses logical window dimensions and can subsequently replace a manual size. Pick a fixed mode before using a custom size if Fit is active.
4. For a proportionally scaled picture, use the arrow beside Remmina’s scaling control and choose **Keep aspect ratio when scaled**. Expect padding if the shapes differ. For direct pixel mapping, use **100% on the target Linux monitor**, turn **Remmina scaled mode off**, and match the guest resolution to the available viewport. Fractional compositor scaling can still resample the image even when the dimensions agree. Changing a monitor’s scale affects all Linux windows on that monitor. Windows’ own Scale setting controls the size of text and apps inside the guest.

The launcher generates its Remmina profile when opening a viewer. Check the scaling control again after reopening. To inspect the inner VDI, set the Horizon desktop’s **Resolution** to **Automatic** where available. With the desktop focused, toggle Horizon out of fullscreen and back to **Fullscreen – Single Monitor** if it retained the old size. A reconnect to Cisco is unnecessary for a display change. [Omnissa’s Windows display settings](https://docs.omnissa.com/HorizonClient-WindowsGuide-V2603/CustomizetheDisplayResolutionandDisplayScalingforaRemoteDesktoponHorizonWindowsClient)

## Type a short value into the local Windows VM

When ordinary paste is unavailable in a local guest field, Remmina has a **Send clipboard content as keystrokes** action. First test with harmless text in Notepad: select the correct VM tab, focus the field and invoke the action from Remmina’s keyboard menu. Check punctuation against the guest keyboard layout. The action types into whichever field has focus; it is not a secure credential channel. Do not use it to bypass a managed desktop’s clipboard policy.

## Use virtual desktops inside the remote Windows desktop

On the host keyboard, Super (often Command on a Mac keyboard) serves as the Windows key. Use **Left Ctrl** when Remmina reserves Right Ctrl as its host key.

| Action | Keys |
|---|---|
| Show Task View | Super + Tab |
| Create and switch to a desktop | Super + Left Ctrl + D |
| Switch to the previous or next desktop | Super + Left Ctrl + Left / Right |
| Close the current desktop | Super + Left Ctrl + F4 |

Start with **Super + Tab**. The apps in Task View tell you which Windows desktop received it. [Microsoft’s Windows shortcut reference](https://support.microsoft.com/en-gb/accessibility/windows/keyboard-shortcuts-in-windows)

| What you see | What to check |
|---|---|
| Linux switches workspaces or opens a panel | The compositor handled the keys. Check its bindings and Remmina’s **Grab all keyboard events** control. On the reference host Super+Tab, Super+Ctrl+D and Super+Ctrl+Left/Right all had Linux bindings. |
| Task View contains the VPN client and Horizon Client | The keys reached the workstation VM. Focus the remote desktop inside Horizon and test with Horizon fullscreen. Outer Remmina fullscreen alone does not establish that Horizon forwarded the keys. |
| Task View contains the remote work apps | The shortcut reached the VDI. Create a second desktop before testing previous/next. |

### Optional Hyprland forwarding

On the reference Hyprland/Omarchy Lua setup, the host-side fix was to pass each conflicting chord to the focused work viewer and retain the normal Linux action everywhere else. Check current bindings with `hyprctl binds -j`. The recipe uses the VM domain name as the Remmina window title. Here is one binding for the example domain:

```lua
-- Omarchy Lua, after the existing keybindings have loaded.
hl.unbind("SUPER + TAB")
o.bind("SUPER + TAB", "Workstation Task View or next workspace", function()
  local w = hl.get_active_window()
  if w and (w.class or ""):lower() == "org.remmina.remmina"
       and w.title == "client-a-work" then
    hl.dispatch(hl.dsp.pass({ window = w }))
  else
    hl.dispatch(hl.dsp.focus({ workspace = "m+1" }))
  end
end)
```

Apply the same window check to the conflicting D and arrow bindings, keeping each chord’s original local action. Check `hyprctl configerrors` and the effective bindings after reloading. The reference host loaded all four forwarding bindings; end-to-end delivery inside the managed Horizon desktop still needs confirmation. If it stops at the workstation VM, use the remote taskbar’s **Task View** button to manage desktops with the mouse.
