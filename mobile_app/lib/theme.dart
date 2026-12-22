import 'package:material_ui/material_ui.dart';
import 'package:shadcn_ui/shadcn_ui.dart';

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

/// Tema de shadcn_ui con la paleta de NexoERP: el azul de marca es el color primario y los estados (exito, aviso,
/// informacion) quedan como colores propios del esquema.
ShadThemeData buildShadTheme() {
  return ShadThemeData(
    brightness: Brightness.light,
    radius: BorderRadius.circular(_radio),
    colorScheme: const ShadColorScheme(
      background: NexoColors.contentBg,
      foreground: NexoColors.textDark,
      card: NexoColors.cardBg,
      cardForeground: NexoColors.textDark,
      popover: NexoColors.cardBg,
      popoverForeground: NexoColors.textDark,
      primary: NexoColors.primary,
      primaryForeground: Colors.white,
      secondary: NexoColors.blueLight,
      secondaryForeground: NexoColors.primaryDark,
      muted: NexoColors.fieldBg,
      mutedForeground: NexoColors.textMuted,
      accent: NexoColors.fieldBg,
      accentForeground: NexoColors.textDark,
      destructive: NexoColors.danger,
      destructiveForeground: Colors.white,
      border: NexoColors.borderSoft,
      input: NexoColors.border,
      ring: NexoColors.primaryLight,
      selection: Color(0x4D1B62B9),
      custom: {
        'success': NexoColors.success,
        'successBg': NexoColors.successBg,
        'warning': NexoColors.warning,
        'warningBg': NexoColors.warningBg,
        'info': NexoColors.info,
        'infoBg': NexoColors.infoBg,
        'dangerBg': NexoColors.dangerBg,
      },
    ),
  );
}

/// Lo que sigue siendo Material (barra superior, barra inferior, transiciones) tomando los colores de la marca. Los
/// botones, campos, tarjetas y avisos ya son de shadcn_ui.
/// La fuente de shadcn_ui: la barra y la navegacion (que siguen siendo de Material) deben usar la misma.
const _fuente = 'packages/shadcn_ui/Geist';

ThemeData ajustarMaterial(BuildContext context, ThemeData base) {
  return base.copyWith(
    textTheme: base.textTheme.apply(fontFamily: _fuente),
    primaryTextTheme: base.primaryTextTheme.apply(fontFamily: _fuente),
    appBarTheme: const AppBarTheme(
      backgroundColor: NexoColors.primary,
      foregroundColor: Colors.white,
      elevation: 0,
      scrolledUnderElevation: 0,
      centerTitle: false,
      titleTextStyle: TextStyle(fontFamily: _fuente, fontSize: 19, fontWeight: FontWeight.w600, color: Colors.white),
    ),
    actionIconTheme: ActionIconThemeData(
      backButtonIconBuilder: (_) => const Icon(LucideIcons.arrowLeft),
      closeButtonIconBuilder: (_) => const Icon(LucideIcons.x),
    ),
    navigationBarTheme: NavigationBarThemeData(
      backgroundColor: NexoColors.cardBg,
      surfaceTintColor: Colors.transparent,
      indicatorColor: NexoColors.blueLight,
      elevation: 0,
      height: 66,
      labelTextStyle: WidgetStateProperty.resolveWith(
        (estados) => TextStyle(
          fontFamily: _fuente,
          fontSize: 12,
          fontWeight: estados.contains(WidgetState.selected) ? FontWeight.w600 : FontWeight.w500,
          color: estados.contains(WidgetState.selected) ? NexoColors.primary : NexoColors.textMuted,
        ),
      ),
      iconTheme: WidgetStateProperty.resolveWith(
        (estados) => IconThemeData(
          size: 22,
          color: estados.contains(WidgetState.selected) ? NexoColors.primary : NexoColors.textMuted,
        ),
      ),
    ),
    progressIndicatorTheme: const ProgressIndicatorThemeData(color: NexoColors.primaryLight),
    pageTransitionsTheme: const PageTransitionsTheme(
      builders: {
        TargetPlatform.android: FadeForwardsPageTransitionsBuilder(),
      },
    ),
  );
}

/// Colores de estado de la paleta, para quien solo tiene el contexto.
extension NexoEsquema on ShadColorScheme {
  Color get success => custom['success']!;
  Color get successBg => custom['successBg']!;
  Color get warning => custom['warning']!;
  Color get warningBg => custom['warningBg']!;
  Color get info => custom['info']!;
  Color get infoBg => custom['infoBg']!;
  Color get dangerBg => custom['dangerBg']!;
}
