package dev.splitframe

import android.app.Activity
import android.content.Context
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.os.Handler
import android.os.Looper
import android.util.Log
import com.android.billingclient.api.AcknowledgePurchaseParams
import com.android.billingclient.api.BillingClient
import com.android.billingclient.api.BillingClient.BillingResponseCode
import com.android.billingclient.api.BillingClient.ProductType
import com.android.billingclient.api.BillingClientStateListener
import com.android.billingclient.api.BillingFlowParams
import com.android.billingclient.api.BillingResult
import com.android.billingclient.api.PendingPurchasesParams
import com.android.billingclient.api.ProductDetails
import com.android.billingclient.api.Purchase
import com.android.billingclient.api.QueryProductDetailsParams
import com.android.billingclient.api.QueryPurchasesParams

/**
 * The one-time purchase, through Google Play's app on the tablet. Its state is used on the main thread
 * only; Play's answers come on other threads and are handed over.
 */
object Billing {
    /** The product's ID in Play Console (Monetize → One-time products). It can't be changed once used. */
    private const val PRODUCT = "full_version"
    private const val TAG = "Billing"

    /** The price as Play shows it, in the buyer's currency; null until known. */
    var price: String? = null; private set
    /** Paid for in a way that takes time (cash at a shop, say); Play hasn't got the money yet. */
    var pending = false; private set
    /** What to tell the user, or null: how what they last asked for ended, else why there's no price. */
    val problem: String? get() = answer ?: trouble

    private var answer: String? = null  // to buying, or looking for an earlier purchase; until they ask again
    private var trouble: String? = null // with reaching Google Play or getting the price; until that works

    private val main = Handler(Looper.getMainLooper())
    private var client: BillingClient? = null
    private var connecting = false
    private var product: ProductDetails? = null
    private var restoring = false // the user asked: say so if there's no purchase

    /** Finds out whether the app is bought, and its price. [restore]: the user asked for it. */
    fun refresh(context: Context, restore: Boolean = false) {
        val app = context.applicationContext
        if (restore) {
            restoring = true
            answer = null
        }
        val client = client ?: BillingClient.newBuilder(app)
            .setListener { result, purchases -> main.post { onPurchase(app, result, purchases) } }
            .enablePendingPurchases(PendingPurchasesParams.newBuilder().enableOneTimeProducts().build())
            .enableAutoServiceReconnection()
            .build().also { client = it }
        if (client.isReady) {
            query(app, client)
        } else if (!connecting) {
            connecting = true
            client.startConnection(object : BillingClientStateListener {
                override fun onBillingSetupFinished(result: BillingResult) {
                    main.post {
                        connecting = false
                        if (result.responseCode == BillingResponseCode.OK) query(app, client) else unreachable(result)
                    }
                }
                override fun onBillingServiceDisconnected() {
                    main.post { connecting = false } // the client reconnects by itself when it's next used
                }
            })
        }
    }

    private fun query(app: Context, client: BillingClient) {
        client.queryPurchasesAsync(QueryPurchasesParams.newBuilder().setProductType(ProductType.INAPP).build()) { result, purchases ->
            main.post {
                if (result.responseCode == BillingResponseCode.OK) {
                    if (product != null) trouble = null
                    update(app, purchases, complete = true)
                    if (restoring && !Unlock.isBought(app) && !pending) {
                        answer = "Google Play has no purchase of Splitframe for this Google account."
                    }
                    restoring = false
                    changed()
                } else {
                    unreachable(result)
                }
            }
        }
        if (product != null) return
        val query = QueryProductDetailsParams.newBuilder().setProductList(listOf(
            QueryProductDetailsParams.Product.newBuilder().setProductId(PRODUCT).setProductType(ProductType.INAPP).build()))
            .build()
        client.queryProductDetailsAsync(query) { result, answer ->
            main.post {
                val found = answer.productDetailsList.firstOrNull()
                val offer = found?.oneTimePurchaseOfferDetailsList?.firstOrNull()
                if (result.responseCode == BillingResponseCode.OK && offer != null) {
                    product = found
                    price = offer.formattedPrice
                    trouble = null
                    changed()
                } else if (result.responseCode == BillingResponseCode.OK) {
                    Log.w(TAG, "Play doesn't offer $PRODUCT here")
                    trouble = "Google Play doesn't offer the purchase right now. Try again later."
                    changed()
                } else {
                    unreachable(result)
                }
            }
        }
    }

    /** Opens Google Play's payment sheet. */
    fun buy(activity: Activity) {
        val client = client ?: return
        val product = product ?: return
        answer = null
        val item = BillingFlowParams.ProductDetailsParams.newBuilder().setProductDetails(product)
        product.oneTimePurchaseOfferDetailsList?.firstOrNull()?.offerToken?.let { item.setOfferToken(it) }
        val result = client.launchBillingFlow(activity,
            BillingFlowParams.newBuilder().setProductDetailsParamsList(listOf(item.build())).build())
        when (result.responseCode) {
            BillingResponseCode.OK -> changed()
            BillingResponseCode.ITEM_ALREADY_OWNED -> refresh(activity)
            else -> {
                answer = explain(result)
                changed()
            }
        }
    }

    /** Google Play's payment sheet closed, or a slow payment went through. */
    private fun onPurchase(app: Context, result: BillingResult, purchases: List<Purchase>?) {
        when (result.responseCode) {
            BillingResponseCode.OK -> {
                update(app, purchases.orEmpty(), complete = false)
                changed()
            }
            BillingResponseCode.USER_CANCELED -> changed()
            BillingResponseCode.ITEM_ALREADY_OWNED -> refresh(app)
            else -> {
                answer = explain(result)
                changed()
            }
        }
    }

    /** [complete]: these are all of the user's purchases, so the app isn't bought if it's not among them. */
    private fun update(app: Context, purchases: List<Purchase>, complete: Boolean) {
        val ours = purchases.filter { p -> p.productsList.any { it.productId == PRODUCT } }
        val paid = ours.filter { it.purchaseState == Purchase.PurchaseState.PURCHASED }
        val before = Unlock.isBought(app)
        val now = Trial.bought(before, paid.isNotEmpty(), online = complete && online(app))
        if (now != before) Unlock.setBought(app, now)
        if (complete || ours.isNotEmpty()) pending = !now && ours.any { it.purchaseState == Purchase.PurchaseState.PENDING }
        // Play gives the money back after three days unless the app confirms it got the purchase. If this
        // fails, the next refresh tries again.
        for (purchase in paid) if (!purchase.isAcknowledged) {
            client?.acknowledgePurchase(
                AcknowledgePurchaseParams.newBuilder().setPurchaseToken(purchase.purchaseToken).build()) { result ->
                if (result.responseCode != BillingResponseCode.OK) {
                    Log.w(TAG, "Couldn't confirm the purchase: ${result.responseCode} ${result.debugMessage}")
                }
            }
        }
    }

    /** Tries again after a problem, showing that it's asking. */
    fun retry(context: Context) {
        answer = null
        trouble = null
        changed()
        refresh(context)
    }

    private fun unreachable(result: BillingResult) {
        val message = explain(result)
        if (restoring) answer = message
        restoring = false
        trouble = message
        changed()
    }

    private fun explain(result: BillingResult): String {
        Log.w(TAG, "Google Play answered ${result.responseCode} ${result.debugMessage}")
        return when (result.responseCode) {
            BillingResponseCode.BILLING_UNAVAILABLE ->
                "Can't buy here: Google Play isn't available, or no Google account is signed in to it."
            BillingResponseCode.NETWORK_ERROR, BillingResponseCode.SERVICE_UNAVAILABLE,
            BillingResponseCode.SERVICE_DISCONNECTED ->
                "Can't reach Google Play. Check the internet connection and try again."
            else -> "Something went wrong in Google Play. Try again later."
        }
    }

    private fun changed() { Unlock.onChange?.invoke() }

    private fun online(context: Context): Boolean {
        val networks = context.getSystemService(ConnectivityManager::class.java)
        return networks.getNetworkCapabilities(networks.activeNetwork)
            ?.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED) == true
    }
}
