import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'services/session.dart';
import 'screens/home_screen.dart';
import 'screens/login_screen.dart';

class AppGate extends StatelessWidget {
  const AppGate({super.key});

  @override
  Widget build(BuildContext context) {
    final session = context.watch<Session>();
    if (session.loading) {
      return const Scaffold(body: Center(child: CircularProgressIndicator()));
    }
    return session.isAuthenticated ? const HomeScreen() : const LoginScreen();
  }
}
