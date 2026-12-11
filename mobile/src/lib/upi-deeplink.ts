import { Linking } from "react-native";

export interface UpiLaunchResult {
  opened: boolean;
  uri: string;
  fallbackReason?: string;
}

/**
 * Launches a native UPI app deep-link when supported on the device.
 * SECURITY: Returning from a UPI app NEVER proves payment completion;
 * the caller must always verify payment status server-side.
 */
export async function launchNativeUpiIntent(
  intentUri: string
): Promise<UpiLaunchResult> {
  if (!intentUri || !intentUri.includes("://")) {
    return {
      opened: false,
      uri: intentUri,
      fallbackReason: "Invalid or missing UPI intent URI.",
    };
  }
  try {
    const supported = await Linking.canOpenURL(intentUri);
    if (!supported) {
      return {
        opened: false,
        uri: intentUri,
        fallbackReason:
          "No compatible UPI app detected on this device/emulator. Use server-side sandbox webhook verification below.",
      };
    }
    await Linking.openURL(intentUri);
    return { opened: true, uri: intentUri };
  } catch (err) {
    return {
      opened: false,
      uri: intentUri,
      fallbackReason:
        err instanceof Error
          ? err.message
          : "Unable to open native UPI app deep link.",
    };
  }
}
