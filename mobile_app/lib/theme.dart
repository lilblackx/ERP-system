import 'package:material_ui/material_ui.dart';

/// Paleta de NexoERP: los mismos colores que la app de escritorio (app/ui/styles.py).
abstract final class NexoColors {
  static const primary = Color(0xFF12459B);
  static const primaryDark = Color(0xFF0E387E);
  static const primaryLight = Color(0xFF1B62B9);
  static const blueLight = Color(0xFFDBEAFE);

  static const contentBg = Color(0xFFF8FAFC);
  static const cardBg = Color(0xFFFFFFFF);
  static const fieldBg = Color(0xFFF1F5F9);
  static const border = Color(0xFFCBD5E1);
  static const borderSoft = Color(0xFFE2E8F0);

  static const textDark = Color(0xFF1E293B);
  static const textSlate = Color(0xFF334155);
  static const textMedium = Color(0xFF475569);
  static const textMuted = Color(0xFF64748B);
  static const textLight = Color(0xFF94A3B8);

  // Los de estado son mas oscuros que en el escritorio: en un telefono al sol el texto de color tiene que leerse
  // (contraste de al menos 4.5:1 sobre blanco y sobre su fondo claro).
  static const success = Color(0xFF166534);
  static const successBg = Color(0xFFDCFCE7);
  static const warning = Color(0xFF92400E);
  static const warningBg = Color(0xFFFEF3C7);
  static const danger = Color(0xFFB91C1C);
  static const dangerBg = Color(0xFFFEE2E2);
  static const info = Color(0xFF0369A1);
  static const infoBg = Color(0xFFEFF6FF);
}

const _radio = 10.0;

ThemeData buildNexoTheme() {
  final scheme = ColorScheme.fromSeed(
    seedColor: NexoColors.primary,
    brightness: Brightness.light,
  ).copyWith(
    primary: NexoColors.primary,
    onPrimary: Colors.white,
    primaryContainer: NexoColors.blueLight,
    onPrimaryContainer: NexoColors.primaryDark,
    secondary: NexoColors.primaryLight,
    onSecondary: Colors.white,
    surface: NexoColors.cardBg,
    onSurface: NexoColors.textDark,
    onSurfaceVariant: NexoColors.textMuted,
    outline: NexoColors.border,
    outlineVariant: NexoColors.borderSoft,
    error: NexoColors.danger,
    onError: Colors.white,
    surfaceTint: Colors.transparent,
  );

  final base = ThemeData(useMaterial3: true, colorScheme: scheme);
  final text = base.textTheme.apply(bodyColor: NexoColors.textDark, displayColor: NexoColors.textDark);

  OutlineInputBorder borde(Color color, [double ancho = 1]) => OutlineInputBorder(
        borderRadius: BorderRadius.circular(_radio),
        borderSide: BorderSide(color: color, width: ancho),
      );

  return base.copyWith(
    scaffoldBackgroundColor: NexoColors.contentBg,
    textTheme: text.copyWith(
      titleLarge: text.titleLarge?.copyWith(fontWeight: FontWeight.w700, color: NexoColors.textSlate),
      titleMedium: text.titleMedium?.copyWith(fontWeight: FontWeight.w600, color: NexoColors.textSlate),
      titleSmall: text.titleSmall?.copyWith(fontWeight: FontWeight.w600, color: NexoColors.textSlate),
      bodySmall: text.bodySmall?.copyWith(color: NexoColors.textMuted),
    ),
    appBarTheme: const AppBarTheme(
      backgroundColor: NexoColors.primary,
      foregroundColor: Colors.white,
      elevation: 0,
      scrolledUnderElevation: 0,
      centerTitle: false,
      titleTextStyle: TextStyle(fontSize: 19, fontWeight: FontWeight.w600, color: Colors.white),
    ),
    cardTheme: CardThemeData(
      color: NexoColors.cardBg,
      elevation: 0,
      margin: EdgeInsets.zero,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(_radio + 2),
        side: const BorderSide(color: NexoColors.borderSoft),
      ),
    ),
    inputDecorationTheme: InputDecorationTheme(
      filled: true,
      fillColor: NexoColors.cardBg,
      isDense: true,
      contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 14),
      hintStyle: const TextStyle(color: NexoColors.textMuted),
      prefixIconColor: NexoColors.textMuted,
      suffixIconColor: NexoColors.textMuted,
      border: borde(NexoColors.border),
      enabledBorder: borde(NexoColors.border),
      focusedBorder: borde(NexoColors.primaryLight, 1.6),
      errorBorder: borde(NexoColors.danger),
      focusedErrorBorder: borde(NexoColors.danger, 1.6),
    ),
    filledButtonTheme: FilledButtonThemeData(
      style: FilledButton.styleFrom(
        backgroundColor: NexoColors.primary,
        foregroundColor: Colors.white,
        minimumSize: const Size.fromHeight(48),
        textStyle: const TextStyle(fontSize: 15, fontWeight: FontWeight.w600),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(_radio)),
      ),
    ),
    outlinedButtonTheme: OutlinedButtonThemeData(
      style: OutlinedButton.styleFrom(
        foregroundColor: NexoColors.primary,
        side: const BorderSide(color: NexoColors.border),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(_radio)),
      ),
    ),
    textButtonTheme: TextButtonThemeData(
      style: TextButton.styleFrom(foregroundColor: NexoColors.primaryLight),
    ),
    floatingActionButtonTheme: FloatingActionButtonThemeData(
      backgroundColor: NexoColors.primary,
      foregroundColor: Colors.white,
      elevation: 2,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
    ),
    navigationBarTheme: NavigationBarThemeData(
      backgroundColor: NexoColors.cardBg,
      surfaceTintColor: Colors.transparent,
      indicatorColor: NexoColors.blueLight,
      elevation: 0,
      height: 66,
      labelTextStyle: WidgetStateProperty.resolveWith(
        (estados) => TextStyle(
          fontSize: 12,
          fontWeight: estados.contains(WidgetState.selected) ? FontWeight.w600 : FontWeight.w500,
          color: estados.contains(WidgetState.selected) ? NexoColors.primary : NexoColors.textMuted,
        ),
      ),
      iconTheme: WidgetStateProperty.resolveWith(
        (estados) => IconThemeData(
          color: estados.contains(WidgetState.selected) ? NexoColors.primary : NexoColors.textMuted,
        ),
      ),
    ),
    chipTheme: base.chipTheme.copyWith(
      backgroundColor: NexoColors.cardBg,
      selectedColor: NexoColors.blueLight,
      side: const BorderSide(color: NexoColors.border),
      labelStyle: const TextStyle(color: NexoColors.textSlate, fontWeight: FontWeight.w500),
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(20)),
      showCheckmark: false,
    ),
    dividerTheme: const DividerThemeData(color: NexoColors.borderSoft, thickness: 1, space: 1),
    listTileTheme: const ListTileThemeData(iconColor: NexoColors.textMedium),
    snackBarTheme: SnackBarThemeData(
      behavior: SnackBarBehavior.floating,
      backgroundColor: NexoColors.textDark,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(_radio)),
    ),
    dialogTheme: DialogThemeData(
      backgroundColor: NexoColors.cardBg,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
    ),
    bottomSheetTheme: const BottomSheetThemeData(
      backgroundColor: NexoColors.cardBg,
      surfaceTintColor: Colors.transparent,
      showDragHandle: true,
    ),
    progressIndicatorTheme: const ProgressIndicatorThemeData(color: NexoColors.primaryLight),
    pageTransitionsTheme: const PageTransitionsTheme(
      builders: {
        TargetPlatform.android: FadeForwardsPageTransitionsBuilder(),
      },
    ),
  );
}
