# Desktop localization

The desktop uses Qt Linguist catalogs. Add user-facing UI strings through
`netbridge.ui.i18n.tr(context, source)` so translators can work with stable
contexts. Place compiled catalogs in `desktop/netbridge/ui/i18n/` using the
`netbridge_<locale>.qm` naming convention. `install_translation()` checks the
system locale and its language fallback before the main window is created.

No translated catalog is shipped yet. When adding one, keep source text in
English, provide the matching `.ts` source catalog, compile it with Qt's
`lrelease`, and test fallback behavior when a locale is unavailable. Android
localization uses Android resource qualifiers and is documented separately.
