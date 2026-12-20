plugins {
    kotlin("jvm") version "2.2.20"
    application
}

group = "dev.lengeas"
version = "0.1.0-alpha1"

repositories {
    mavenCentral()
}

dependencies {
    implementation("org.jetbrains.kotlinx:kotlinx-serialization-json:1.9.0")
}

kotlin {
    jvmToolchain(21)
}

application {
    mainClass.set("dev.lengeas.sdk.conformance.MainKt")
}

tasks.register<JavaExec>("conformanceRun") {
    group = "conformance"
    description = "Run the SDK conformance scenario against the testing API."
    mainClass.set("dev.lengeas.sdk.conformance.MainKt")
    classpath = sourceSets["main"].runtimeClasspath
    environment(
        "CONFORMANCE_BASE_URL",
        providers.environmentVariable("CONFORMANCE_BASE_URL").getOrElse("http://127.0.0.1:8788"),
    )
}
