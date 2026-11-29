// A user submission on the home page may start its newly created chat once.
// Deliberately held in memory: reloads, other tabs and saved-chat navigation
// never turn an unanswered transcript into permission for another model call.
const pending = new Set<string>()

export function markInitialChatSubmission(chatId: string) {
  pending.add(chatId)
}

export function consumeInitialChatSubmission(chatId: string): boolean {
  return pending.delete(chatId)
}
