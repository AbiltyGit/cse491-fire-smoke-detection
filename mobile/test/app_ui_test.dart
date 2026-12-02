import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pyroguard_mobile/main.dart';
import 'package:pyroguard_mobile/services/api_service.dart';
import 'package:pyroguard_mobile/services/fcm_service.dart';

void main() {
  testWidgets('All 4 screens render without overflow and core flows work',
      (WidgetTester tester) async {
    // Test on a compact mobile viewport (360x740) to catch any overflow issues.
    tester.view.physicalSize = const Size(360, 740);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    // Point ApiService to an unreachable port so it deterministically uses demo data.
    final apiService = ApiService(baseUrl: 'http://127.0.0.1:1');
    final fcmService = FcmService();

    await tester.pumpWidget(
      PyroGuardApp(
        apiService: apiService,
        fcmService: fcmService,
      ),
    );
    await tester.pumpAndSettle();

    // 1. Alerts Dashboard
    expect(find.text('PyroGuard Alerts'), findsOneWidget);
    expect(find.textContaining('Unacknowledged Alert(s)'), findsOneWidget);
    expect(find.text('FLAME & SMOKE'), findsOneWidget);
    expect(find.text('SMOKE DETECTED'), findsOneWidget);

    // Test filter chips
    await tester.tap(find.text('Smoke'));
    await tester.pumpAndSettle();
    expect(find.text('SMOKE DETECTED'), findsOneWidget);
    expect(find.text('FLAME & SMOKE'), findsNothing);

    await tester.tap(find.text('All'));
    await tester.pumpAndSettle();
    expect(find.text('FLAME & SMOKE'), findsOneWidget);

    // 2. Open Alert Detail & verify bounding-box screen + Acknowledge flow
    await tester.tap(find.text('FLAME & SMOKE'));
    await tester.pumpAndSettle();
    expect(find.text('Incident Details'), findsOneWidget);

    // Scroll down to Bounding Boxes section and Acknowledge button
    await tester.scrollUntilVisible(
      find.text('Acknowledge Alert'),
      200,
      scrollable: find.byType(Scrollable).last,
    );
    expect(find.text('Detected Bounding Boxes (2)'), findsOneWidget);
    expect(find.text('Acknowledge Alert'), findsOneWidget);
    await tester.tap(find.text('Acknowledge Alert'));
    await tester.pumpAndSettle();
    expect(find.text('Alert Acknowledged'), findsOneWidget);

    // Navigate back to Alerts
    await tester.tap(find.byIcon(Icons.arrow_back));
    await tester.pumpAndSettle();
    expect(find.text('PyroGuard Alerts'), findsOneWidget);

    // 3. Cameras Tab
    await tester.tap(find.text('Cameras'));
    await tester.pumpAndSettle();
    expect(find.text('Monitored Cameras'), findsOneWidget);
    expect(find.text('CAM-01 · Main Warehouse'), findsOneWidget);
    expect(find.text('ONLINE'), findsNWidgets(2));
    expect(find.text('PAUSED'), findsOneWidget);

    // 4. Settings / FCM Tab
    await tester.tap(find.text('Settings'));
    await tester.pumpAndSettle();
    expect(find.text('FCM & Settings'), findsOneWidget);
    expect(find.text('Firebase Cloud Messaging (FCM)'), findsOneWidget);
    expect(find.text('Backend FastAPI Connection'), findsOneWidget);
    expect(find.text('Trigger Local Test Alert'), findsOneWidget);
  });
}
