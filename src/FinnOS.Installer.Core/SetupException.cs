namespace FinnOS.Installer.Core;

/// <summary>A failure whose message is written for the person using the app.</summary>
public sealed class SetupException(string message, Exception? inner = null) : Exception(message, inner);
