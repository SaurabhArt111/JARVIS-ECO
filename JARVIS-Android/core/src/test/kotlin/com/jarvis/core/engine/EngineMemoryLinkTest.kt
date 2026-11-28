package com.jarvis.core.engine

import com.jarvis.core.brain.Brain
import com.jarvis.core.brain.Vault
import com.jarvis.core.link.CmdResult
import com.jarvis.core.link.PcLink
import com.jarvis.core.lock.LockState
import com.jarvis.core.model.Origin
import com.jarvis.core.model.ReplyKind
import com.jarvis.core.settings.Keys
import com.jarvis.core.testing.FakeLlm
import com.jarvis.core.testing.TestEnv
import com.jarvis.core.tools.impl.ToolRegistry
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.nio.file.Files

/** The engine's memory + PC-link step: answers from the vault, alias expansion, learned commands, handing PC-only requests to the PC. */
class EngineMemoryLinkTest {
    private val env = TestEnv()
    private val llm = FakeLlm()
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Unconfined)
    private val brain = Brain(Vault(Files.createTempDirectory("brain").toFile()))
    private val sent = ArrayList<String>()
    private var connected = true
    private val pc = object : PcLink {
        override fun paired() = true
        override fun connected() = connected
        override fun pcName() = "Saurabh-PC"
        override suspend fun runOnPc(text: String, origin: String, timeoutMs: Long): CmdResult {
            sent += text
            return if (connected) CmdResult(true, "Snapped Chrome to the left.") else CmdResult(false, "Your PC isn't connected right now.", "error", true)
        }
    }
    private val engine = DefaultAssistantEngine(
        env.services, llm, scope, ToolRegistry.default(env.services, settleMs = 0), onlineProvider = { true }, rng = kotlin.random.Random(1),
        brain = brain, pcProvider = { pc },
    )

    @After fun tearDown() { scope.cancel() }
    private fun submit(text: String, origin: Origin = Origin.TEXT, lock: LockState = LockState.UNLOCKED) = runBlocking { engine.submit(text, origin, lock) }

    @Test fun memoryIsAnsweredWithoutTheAi() {
        val r = submit("Rahul is my brother")
        assertTrue(r.ok && "Rahul is your brother" in r.text)
        val q = submit("what do you know about my brother")
        assertEquals(ReplyKind.CHAT, q.kind)
        assertTrue("Relation: user's brother" in q.text)
        assertTrue(llm.requests.isEmpty() && llm.chatRequests.isEmpty())
    }

    @Test fun pcOnlyRequestsAreHandedOverAndExplicitTargetsStripped() {
        val r = submit("snap chrome to the left")
        assertEquals(listOf("snap chrome to the left"), sent)
        assertEquals("On your PC: Snapped Chrome to the left.", r.text)
        submit("open vs code on my computer")
        assertEquals("open vs code", sent.last())
        connected = false
        val off = submit("minimise spotify")
        assertFalse(off.ok)
        assertTrue("isn't connected" in off.text)
    }

    @Test fun aRequestFromThePcIsNeverHandedBack() {
        llm.say("Okay.")
        submit("type hello world", Origin.REMOTE)
        assertTrue(sent.isEmpty())
    }

    @Test fun aliasesAreExpandedBeforeTheAgentAndMemoryReachesThePrompt() {
        submit("Rahul is my brother")
        llm.say("Sure.")
        submit("tell me a joke about my brother")
        val sys = llm.requests.last().first()["content"].toString()
        val user = llm.requests.last().last()["content"].toString()
        assertTrue("tell me a joke about Rahul" in user)
        assertTrue("MEMORY" in sys && "Rahul [person]" in sys)
        assertTrue("Saurabh-PC" in sys)
    }

    @Test fun lockedPhoneKeepsMemoryPrivate() {
        env.settings.setFlag(Keys.LOCK_MODE_ENABLED, true)
        submit("Rahul is my brother")
        val r = submit("what do you know about Rahul", Origin.LOCK_SCREEN, LockState.LOCKED_SECURE)
        assertFalse(r.ok)
        assertTrue("Unlock" in r.text)
    }

    @Test fun learnedCommandsRunEachStep() {
        submit("when I say focus mode, snap chrome left and minimise spotify")
        val r = submit("focus mode")
        assertEquals(listOf("snap chrome left", "minimise spotify"), sent)
        assertTrue(r.text.startsWith("Focus mode: On your PC:"))
    }
}
