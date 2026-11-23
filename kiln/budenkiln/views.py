from django.shortcuts import render, get_object_or_404
from django.http import JsonResponse, HttpResponse
from rest_framework import status
from rest_framework.decorators import api_view
from budenkiln.models import TemperatureCurve, TemperaturePoint
from budenkiln.serializers import TemperaturePointSerializer, TemperatureCurveSerializer

from functools import wraps
from django.db import transaction
from .rpc import ControllerUnavailable, controller_rpc


def controller_errors(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        try:
            return view(*args, **kwargs)
        except ControllerUnavailable:
            return JsonResponse({"error": "Controller unavailable; command delivery may be unknown. Request was not retried."}, status=503)
    return wrapped


def live(request):
    return JsonResponse({"web": "ok"})


@controller_errors
def ready(request):
    result = controller_rpc("status", None)
    return JsonResponse(result, status=200 if result["controller"] else 503)

# Create your views here.
def index(request):
    existing_curves = TemperatureCurve.objects.all()
    context = {"existing_curves": existing_curves}
    return render(request, 'budenkiln/index.html', context)

@api_view(['POST'])
def setCurve(request):
    serializer = TemperatureCurveSerializer(data=request.data)
    if serializer.is_valid():
        serializer.save()
        return JsonResponse(serializer.data, status=status.HTTP_201_CREATED)
    return JsonResponse(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

@api_view(['POST'])
@controller_errors
def setPoint(request, name):
    print("SetPoint request for curve {}".format(name))
    curve = get_object_or_404(TemperatureCurve, name=name)

    serializer = TemperaturePointSerializer(data=request.data, many=True)
    if serializer.is_valid():
        # Remove old points and override with new if valid
        with transaction.atomic():
            TemperaturePoint.objects.filter(curve=curve).delete()
            serializer.save(curve=curve)
        curve_points = curve.get_points_as_dict()

        rpc_reply = controller_rpc("set_curve", curve_points)

        return JsonResponse(serializer.data, safe=False, status=status.HTTP_201_CREATED)
    return  JsonResponse(serializer.errors, safe=False, status=status.HTTP_400_BAD_REQUEST)

@api_view(['GET'])
@controller_errors
def getTemperatureHistory(request):
    temperature_history = controller_rpc("get_temp_history", None)

    return JsonResponse(temperature_history)

@api_view(['POST'])
@controller_errors
def shutdownBudenkiln(request):
    controller_rpc("shutdown_kiln", None)
    return HttpResponse(status=status.HTTP_200_OK)
