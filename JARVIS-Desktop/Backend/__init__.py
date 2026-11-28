"""Jarvis backend, by area:

    core          the Engine (request pipeline), settings, safety, health, storage, start-up, power saving
    ai            the brain: Brain -> Interpreter (Quick local model) -> Tools / Chatbot / Agent; LLM gateway with automatic switching; LocalLLM engine
    voice         microphone hub (barge-in, follow-up), wake word, speech recognition, speech output, ducking
    system        apps, windows / displays, volume / brightness, device info, file organising
    integrations  browsers, media, now playing, images, WhatsApp / Telegram
    productivity  reminders, timers, tasks, notes, agenda, time parsing
    addons        downloadable components and the features that install them automatically
"""
