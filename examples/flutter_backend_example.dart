// Example: Calling Aix Gemini Gateway from a Flutter app via YOUR OWN trusted backend.
// NEVER embed GATEWAY_API_KEY inside a compiled Flutter APK/IPA or web bundle.
//
// Your backend (Node.js/Python/Dart shelf) holds GATEWAY_API_KEY in an env var,
// authenticates your app user, and forwards requests to:
//   https://aixrouter.onrender.com/v1/chat/completions

import 'dart:convert';
import 'package:http/http.dart' as http;

class AixChatClient {
  // Point this to YOUR backend proxy (e.g. https://api.yourapp.com/ai/chat),
  // NOT directly to the gateway with a hardcoded secret key.
  final String backendChatEndpoint;
  final String userSessionToken;

  AixChatClient({
    required this.backendChatEndpoint,
    required this.userSessionToken,
  });

  Future<String> sendMessage(String prompt, {String model = 'aix-auto'}) async {
    final response = await http.post(
      Uri.parse(backendChatEndpoint),
      headers: {
        'Content-Type': 'application/json',
        'Authorization': 'Bearer $userSessionToken',
      },
      body: jsonEncode({
        'model': model,
        'messages': [
          {'role': 'user', 'content': prompt},
        ],
        'stream': false,
      }),
    );

    if (response.statusCode != 200) {
      throw Exception('AI request failed (${response.statusCode}): ${response.body}');
    }
    final data = jsonDecode(response.body) as Map<String, dynamic>;
    final choices = data['choices'] as List<dynamic>;
    return choices[0]['message']['content'] as String;
  }
}
