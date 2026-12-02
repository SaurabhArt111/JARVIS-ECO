# JARVIS release shrinking rules.
# Components are referenced from the manifest (kept by AGP).
# sherpa-onnx: the native library calls back into these classes by name (JNI) - keep them and their fields exactly.
-keep class com.k2fsa.sherpa.onnx.** { *; }
# Tool classes are looked up by name in logs only; nothing else is reflective.
-keepattributes SourceFile,LineNumberTable
