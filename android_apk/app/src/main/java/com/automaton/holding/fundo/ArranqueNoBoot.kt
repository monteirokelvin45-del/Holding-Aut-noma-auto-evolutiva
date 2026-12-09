package com.automaton.holding.fundo

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log

/**
 * Depois de o telefone reiniciar, a holding volta a ligar-se — se o
 * Presidente tiver dito que sim.
 *
 * ## Porque é que isto é necessário
 *
 * Um serviço em primeiro plano não sobrevive a um reinício do telefone. Sem
 * este receptor, o Presidente reiniciava o telemóvel e a app ficava «já vem
 * ligada» só até ao próximo reboot — uma promessa que se quebra sozinha é
 * pior do que uma promessa menor.
 *
 * ## Porque é que respeita o consentimento
 *
 * `ServicoDaHolding.devePerguntar` é `false` quando o Presidente já
 * respondeu. Só nesse caso se arranca aqui: quem disse «Não» não pode
 * encontrar a notificação persistente depois de reiniciar o telefone. Um
 * reinício não é consentimento.
 */
class ArranqueNoBoot : BroadcastReceiver() {

    override fun onReceive(context: Context, intent: Intent?) {
        if (intent?.action != Intent.ACTION_BOOT_COMPLETED &&
            intent?.action != Intent.ACTION_MY_PACKAGE_REPLACED
        ) {
            return
        }
        // Reagendar o trabalho: o WorkManager sobrevive ao reboot, mas
        // reagendar é idempotente (`KEEP`) e cobre o caso de a app ter sido
        // actualizada por cima de uma versão que ainda não o agendava.
        TrabalhoDeSincronizacao.agendar(context)

        // Três casos, três desfechos — e é esta distinção que faltava:
        //
        //   ainda não perguntado -> não arrancar (a app pergunta no 1.º abrir)
        //   disse «sim»          -> arrancar
        //   disse «não»          -> não arrancar, nunca
        //
        // Antes lia-se `devePerguntar`, que só distingue «já perguntei» de
        // «não perguntei». Quem tinha dito NÃO via o serviço arrancar em cada
        // actualização (MY_PACKAGE_REPLACED). Uma recusa não expira.
        if (ServicoDaHolding.devePerguntar(context)) {
            Log.i(TAG, "Sem consentimento registado: serviço não arranca no boot.")
            return
        }
        if (!ServicoDaHolding.consentiu(context)) {
            Log.i(TAG, "O Presidente recusou o serviço: não arranca no boot.")
            return
        }
        ServicoDaHolding.arrancar(context)
        Fcm.registarToken(context)
    }

    private companion object {
        const val TAG = "HoldingBoot"
    }
}
