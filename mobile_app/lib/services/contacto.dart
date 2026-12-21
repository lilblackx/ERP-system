import 'package:url_launcher/url_launcher.dart';

/// El telefono tal como lo pide WhatsApp (codigo de pais y solo digitos). Un numero local venezolano
/// (0414-1234567 o 4141234567) lleva el 58. Null si no parece un numero.
String? numeroWhatsApp(String telefono) {
  final texto = telefono.trim();
  var digitos = texto.replaceAll(RegExp(r'\D'), '');
  if (digitos.length < 10) return null;
  if (texto.startsWith('+')) return digitos;
  if (digitos.startsWith('00')) return digitos.substring(2);
  if (digitos.startsWith('0')) digitos = '58${digitos.substring(1)}';
  if (digitos.length == 10 && digitos.startsWith('4')) digitos = '58$digitos';
  return digitos;
}

Uri uriLlamada(String telefono) => Uri(scheme: 'tel', path: telefono.replaceAll(RegExp(r'[^0-9+]'), ''));

Uri? uriWhatsApp(String telefono) {
  final numero = numeroWhatsApp(telefono);
  return numero == null ? null : Uri.https('wa.me', '/$numero');
}

/// False si el telefono no tiene una app que abra el enlace.
Future<bool> abrirEnlace(Uri uri) async {
  try {
    return await launchUrl(uri, mode: LaunchMode.externalApplication);
  } catch (_) {
    return false;
  }
}
