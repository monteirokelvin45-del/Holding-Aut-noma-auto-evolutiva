// Configuração do módulo :app — Kotlin 2.0 + Jetpack Compose (Material 3).
plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
    id("org.jetbrains.kotlin.plugin.serialization")
}

// ---------------------------------------------------------------------------
// Valores injectados em tempo de build (BuildConfig).
//
// Declarados ao nível do script, e não dentro de defaultConfig: o bloco
// buildTypes.release também os usa, e uma `val` declarada dentro de
// defaultConfig não é visível lá — foi exactamente esse o erro de compilação
// do primeiro build no CI ("Unresolved reference: urlExplicita").
// ---------------------------------------------------------------------------
//   -Pautomaton.baseUrl=...  ou  AUTOMATON_BASE_URL no ambiente.
//
// Sem valor explícito, o build de **debug** aponta para
// http://10.0.2.2:8000 — o alias documentado do emulador Android para a
// máquina anfitriã, ou seja, o endereço do backend local. O release exige a
// URL explícita (ver buildTypes), porque um APK de produção a apontar para o
// emulador seria inútil.
// O valor por omissão anterior, https://automaton-holding.fly.dev, não
// corresponde a serviço nenhum: instalava-se o APK e falhava tudo com "erro
// de rede", sem forma de perceber que o endereço vinha do build.
val urlExplicita: String? = (project.findProperty("automaton.baseUrl") as String?)
    ?: System.getenv("AUTOMATON_BASE_URL")
val baseUrlPadrao: String = urlExplicita ?: "http://10.0.2.2:8000"

// Token do APK (header X-Automaton-Token). Nunca commitar valores reais:
// passar via -Pautomaton.token=... ou AUTOMATON_API_TOKEN no ambiente.
val apiToken: String = (project.findProperty("automaton.token") as String?)
    ?: System.getenv("AUTOMATON_API_TOKEN")
    ?: ""

android {
    namespace = "com.automaton.holding"
    compileSdk = 35

    // Fonte opcional do FCM (ver o bloco de dependências mais abaixo).
    //
    // O directorio `src/fcm/` só entra no build com `-PFCM_ACTIVO=true`. É o
    // único sítio onde vive código que depende do Firebase, para que o build
    // por omissão continue a compilar sem `google-services.json`.
    val fcmActivoProp = (findProperty("FCM_ACTIVO") as String?)?.toBoolean() == true
    if (fcmActivoProp) {
        sourceSets.getByName("main") {
            java.srcDir("src/fcm/java")
            manifest.srcFile("src/fcm/AndroidManifest.xml")
        }
    }

    defaultConfig {
        applicationId = "com.automaton.holding"
        minSdk = 26            // BiometricPrompt + WebSocket nativo
        targetSdk = 35
        // VERSÃO — derivada do git, não escrita à mão.
        //
        // Até 2026-12-07 era `versionCode = 1` e `versionName = "1.0.0"`,
        // fixos. Duas consequências, as duas más:
        //
        //   1. todos os builds saíam como «1.0.0», portanto a versão não
        //      identificava nada — não servia para dizer «instalaste a de
        //      ontem?»;
        //   2. um `versionCode` que nunca sobe torna a app inactualizável por
        //      mecanismos que comparam códigos, e esconde o facto de estarmos
        //      a distribuir builds diferentes com o mesmo número.
        //
        // O número vem do histórico do git: `git rev-list --count HEAD` é
        // monotónico (cada commit soma 1) e reinicia sozinho se o repositório
        // for recriado. A versão legível combina a tag mais recente com a
        // distância até ela — `git describe` —, que é a convenção que não
        // engana: `1.1.0-4-gabc123` quer dizer «4 commits depois da tag
        // 1.1.0», não «é a 1.1.0».
        //
        // ATENÇÃO: o `fetch-depth` do checkout importa — e falhou em silêncio.
        //
        // A primeira versão disto correu com o `actions/checkout` por omissão
        // (--depth 1). Medido no APK publicado: `versionName` saiu certo
        // (`139a909`, do `git describe`), mas `versionCode` saiu **1** — porque
        // `git rev-list --count HEAD` num clone raso conta UM commit. O `try`
        // engoliu o número em vez de o considerar inválido, e o resultado foi um
        // APK a dizer «versão 1» num repositório com 300 commits. Reproduzido
        // com um clone `--depth 1`: conta = 1.
        //
        // Duas proteções, e a segunda é a que interessa:
        //   1. o workflow faz `fetch-depth: 0` (histórico completo);
        //   2. se a contagem vier 1 ou o clone for raso e houver git, o build
        //      FALHA. Uma versão errada em silêncio é pior do que um build
        //      vermelho: só se descobre quando já se instalou.
        fun git(vararg args: String): String? = try {
            val resultado = providers.exec {
                commandLine("git", *args)
                workingDir = rootDir
                isIgnoreExitValue = true
            }
            if (resultado.result.get().exitValue == 0) {
                resultado.standardOutput.asText.get().trim().ifBlank { null }
            } else {
                null
            }
        } catch (e: Exception) {
            logger.lifecycle("aviso: git indisponível (${e.message})")
            null
        }

        val contaCommits = git("rev-list", "--count", "HEAD")?.toIntOrNull()
        val descricao = git("describe", "--tags", "--always", "--dirty=-sujo") ?: "1.0.0"
        val raso = git("rev-parse", "--is-shallow-repository") == "true"
        val temGit = git("rev-parse", "--git-dir") != null

        if (temGit && (contaCommits == null || contaCommits <= 1 || raso)) {
            throw GradleException(
                "versionCode não derivável: commits=${contaCommits ?: "?"}, clone raso=$raso. " +
                    "O checkout precisa de `fetch-depth: 0` — sem isso todos os builds " +
                    "dizem «versão 1» e nenhum se distingue do anterior."
            )
        }
        // Só um build a partir de um zip (sem git) fica com 1 / 1.0.0, e nesse
        // caso fica dito em voz alta: um build que não sabe a sua versão não
        // deve inventar uma, mas também não deve fingir que sabe.
        if (!temGit) {
            logger.lifecycle("aviso: sem git; versão fica 1 / 1.0.0 (build não identificado)")
        }
        versionCode = contaCommits ?: 1
        versionName = descricao

        // Ver o bloco no topo do ficheiro.
        buildConfigField("String", "BASE_URL", "\"$baseUrlPadrao\"")

        buildConfigField("String", "API_TOKEN", "\"$apiToken\"")
    }

    buildTypes {
        release {
            // Um release a apontar para o emulador (ou sem URL) não serve.
            //
            // IMPORTANTE: este bloco é avaliado na fase de configuração, que
            // corre para *qualquer* tarefa — inclusive assembleDebug. Lançar
            // aqui sem mais partia os builds de debug quando a URL não estava
            // definida. Só falha se alguém pedir efectivamente um release.
            if (urlExplicita.isNullOrBlank()) {
                val pedeRelease = gradle.startParameter.taskNames.any {
                    it.contains("release", ignoreCase = true)
                }
                if (pedeRelease) {
                    throw GradleException(
                        "Build de release sem URL do backend: passe " +
                            "-Pautomaton.baseUrl=https://... ou defina AUTOMATON_BASE_URL."
                    )
                }
            } else {
                buildConfigField("String", "BASE_URL", "\"$urlExplicita\"")
            }
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro"
            )
            // ASSINATURA DO RELEASE — clarificada na revisão de 2026-12-07.
            //
            // Antes: `signingConfigs.findByName("release") ?: signingConfigs
            // .getByName("debug")`. Lido à pressa dá a impressão de um fallback
            // inofensivo; fui verificar e cada metade é outra coisa:
            //
            //   · este ficheiro NÃO declara nenhum `signingConfigs`, portanto
            //     `findByName("release")` aqui é sempre null;
            //   · o CI, quando há chave de release, ACRESCENTA ao fim do
            //     ficheiro um bloco `signingConfigs { create("release") }` e
            //     redefine `buildTypes.release.signingConfig` — e como fala por
            //     último, a assinatura injectada ganha;
            //   · sem chave de release, este `?:` assinava MESMO com a chave de
            //     debug, sem dizer nada.
            //
            // A chave de debug é pública (palavra-passe `android`, em todas as
            // máquinas do mundo): um release assinado com ela não protege
            // nada. O build de release já está desligado sem chave
            // (`release_ok`), mas uma linha que produz um artefacto inseguro em
            // silêncio não deve depender de outro ficheiro estar correcto. Fica
            // explícita, com o nome do que faz.
            //
            // O APK de DEBUG — o que se instala neste telefone — recebe a sua
            // assinatura injectada pelo build (`-Pandroid.injected.signing.*`).
            signingConfig = signingConfigs.getByName("debug")
        }
        debug {
            isMinifyEnabled = false
            applicationIdSuffix = ".debug"
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    kotlinOptions {
        jvmTarget = "17"
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    packaging {
        resources {
            excludes += setOf(
                "/META-INF/{AL2.0,LGPL2.1}",
                "META-INF/DEPENDENCIES",
                "META-INF/LICENSE*"
            )
        }
    }

    testOptions {
        // Os testes de contrato correm na JVM; android.util.Log não existe lá.
        unitTests.isReturnDefaultValues = true
    }

    lint {
        abortOnError = false
        checkReleaseBuilds = false
    }
}

dependencies {
    val composeBom = platform("androidx.compose:compose-bom:2024.11.00")
    implementation(composeBom)
    androidTestImplementation(composeBom)

    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.8.7")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.8.7")
    implementation("androidx.activity:activity-compose:1.9.3")
    // FragmentActivity: necessária para o BiometricPrompt (aprovações).
    implementation("androidx.fragment:fragment-ktx:1.8.5")

    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-graphics")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-icons-extended")
    debugImplementation("androidx.compose.ui:ui-tooling")

    // Biometria (aprovação de gastos e saques).
    // NOTA: a linha "1.2.0-alpha05" não corresponde a nenhum artefacto
    // publicado — as versões reais da 1.2.x são 1.2.0-alpha01..alpha06.
    // 1.1.0 é a estável mais recente e tem tudo o que usamos
    // (BIOMETRIC_STRONG/WEAK, setAllowedAuthenticators).
    implementation("androidx.biometric:biometric:1.1.0")

    // ------------------------------------------------------------ widget --
    // Jetpack Glance: o widget da Holding.
    //
    // 1.1.1 e não 1.2.x: a 1.2 exige compileSdk 36 e o projecto está em 35.
    // Glance corre sobre appwidget-remoteviews, que traz o appwidget e o
    // compose-runtime como dependências — só se declaram o glance-appwidget
    // (o wrapper) e o material3 para os temas.
    implementation("androidx.glance:glance-appwidget:1.1.1")
    implementation("androidx.glance:glance-material3:1.1.1")
    // WorkManager: o `updatePeriodMillis` do AppWidgetProvider tem mínimo de
    // 30 min e o sistema trata-o como «quando lhe apetecer». O widget do saldo
    // usa um trabalho periódico de 15 min com rede garantida.
    implementation("androidx.work:work-runtime-ktx:2.9.1")

    // Rede: OkHttp (REST + WebSocket) e kotlinx.serialization
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    implementation("org.jetbrains.kotlinx:kotlinx-serialization-json:1.7.3")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.9.0")

    // --------------------------------------------------- push (opcional) --
    // O FCM exige `google-services.json` para este package e um projecto no
    // Firebase Console. Nenhum dos dois existe ainda, e um JSON inventado
    // parte o build. Em vez de deixar código morto ou de fingir que há push:
    //
    //   ./gradlew assembleDebug -PFCM_ACTIVO=true
    //
    // Liga a fonte `src/fcm/` (que tem o serviço de mensagens e o manifesto)
    // e as dependências. Sem a propriedade, nada disto entra no APK e a app
    // diz honestamente «push por configurar» — a sincronização de 15 min é
    // que traz as decisões.
    //
    // Passos completos: docs/OPERACAO_EM_FUNDO.md
    val fcmActivo = (findProperty("FCM_ACTIVO") as String?)?.toBoolean() == true
    if (fcmActivo) {
        implementation(platform("com.google.firebase:firebase-bom:33.7.0"))
        implementation("com.google.firebase:firebase-messaging")
    }

    testImplementation("junit:junit:4.13.2")
    androidTestImplementation("androidx.test.ext:junit:1.2.1")
    androidTestImplementation("androidx.test.espresso:espresso-core:3.6.1")
    androidTestImplementation("androidx.compose.ui:ui-test-junit4")
}
